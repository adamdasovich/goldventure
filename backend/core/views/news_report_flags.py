"""
ViewSet for technical-report flags (NI 43-101 / PEA / PFS / DFS / MRE).

Mirrors the financing-flag flow in news_flags.py but parallel:
 - list pending/processed/dismissed flags (superuser-only)
 - submit a report PDF URL -> creates a DocumentProcessingJob (docling/GPU
   orchestrator picks it up automatically) and links it on the flag
 - dismiss as false positive (scoped under reason='report_false_positive'
   so it doesn't suppress financing-flag detection on the same URL)
 - proxy the linked DocumentProcessingJob status so the page can show progress
"""

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from ..permissions import IsSuperUser
from rest_framework.response import Response

from ..security_utils import is_safe_url

logger = logging.getLogger(__name__)


def _locked_pending(flag_id):
    """
    The flag row locked for the rest of the transaction, or the 409 to
    return when it is no longer pending. approve_pick and reject_pick
    (core/report_queue.py) lock the row; a submit or dismiss that read it
    unlocked and then did a full save() wrote over a concurrent approval,
    leaving that approval's job orphaned and still bound for the GPU.
    """
    from core.models import NewsReportFlag

    # of=('self',): reviewed_by is nullable, and Postgres refuses FOR UPDATE
    # on the nullable side of the outer join select_related adds for it.
    flag = (NewsReportFlag.objects.select_for_update(of=('self',))
            .select_related('news_release__company', 'reviewed_by').get(pk=flag_id))
    if flag.status != 'pending':
        who = flag.reviewed_by.username if flag.reviewed_by else 'the nightly hunt'
        return None, Response(
            {'error': f'Flag {flag.id} was {flag.status} by {who} meanwhile; reload the page'},
            status=status.HTTP_409_CONFLICT)
    return flag, None


# How many reviewed flags the page's Done tab may ask for at once.
LIST_LIMIT_MAX = 500

# A flag closed on a job in one of these states (or on a job no longer on
# file) is waiting for a document that will never arrive: nothing retries a
# failed job and the GPU never claims a cancelled one. The page lists such
# flags (list ?job=failed) and `reopen` puts one back in review.
DEAD_JOB_STATUSES = ('failed', 'cancelled')


def default_report_type(flag):
    """
    The report type of a submission that names none: what the release's
    headline reads as (the hunt's own reading, so a PEA goes to the GPU as a
    PEA whichever way it was queued), else NI 43-101. "Use this" on a
    shortlist entry sends no type; of the 53 reports submitted by hand in the
    90 days to 2026-12-07, 52 kept the form's NI 43-101.
    """
    from core.models import NewsReportFlag
    from mcp_servers.report_hunter import detect_report_type

    valid = {choice[0] for choice in NewsReportFlag.REPORT_TYPE_CHOICES}
    guess = detect_report_type(flag.news_release.title or '')
    return guess if guess in valid else 'ni43101'


def jobs_on_file(urls):
    """
    {canonical address: {'job_id', 'status'}} for the addresses that already
    have a DocumentProcessingJob: what process-report would find for each
    (report_queue.existing_job: the exact address, the live row first), in
    one query for a page of shortlists. The page says so on the row before
    "Use this" is clicked: on 2026-12-07 the owner took a row whose PDF had
    been processed ten days before, the flag closed on that copy with
    nothing queued, and it read as "nothing happened".
    """
    from core import report_queue
    from core.models import DocumentProcessingJob

    best = {}
    if not urls:
        return best
    for job_id, url, job_status in (DocumentProcessingJob.objects.filter(url__in=list(urls))
                                    .values_list('id', 'url', 'status')):
        rank = (report_queue._JOB_STATUS_RANK.get(job_status, 1), -job_id)
        if url not in best or rank < best[url][0]:
            best[url] = (rank, job_id, job_status)
    return {url: {'job_id': job_id, 'status': job_status}
            for url, (_, job_id, job_status) in best.items()}


def _shortlist_with_jobs(candidates, on_file, doubts=False, hosts=None):
    """
    The stored shortlist, each entry with `on_file` where a job holds its
    address and, for the page's cards (`doubts`), `doubt` where the hunt
    itself doubts the row is the report (report_hunter.candidate_doubt) and
    `unfetchable` where the GPU worker would refuse the address
    (core/gpu_fetch.py; `hosts` is its company_domains()).
    """
    from core import gpu_fetch
    from mcp_servers.report_hunter import candidate_doubt, canonical_document_url

    out = []
    for cand in candidates or []:
        if not isinstance(cand, dict):
            out.append(cand)
            continue
        extra = {}
        job = on_file.get(canonical_document_url(cand.get('url') or ''))
        if job:
            extra['on_file'] = job
        doubt = candidate_doubt(cand) if doubts else ''
        if doubt:
            extra['doubt'] = doubt
        if hosts is not None and not gpu_fetch.will_fetch(cand.get('url') or '', hosts):
            extra['unfetchable'] = True
        out.append(dict(cand, **extra) if extra else cand)
    return out


def _supersede_held_pick(flag, verdict, report_url=''):
    """
    A held Jev pick on a flag a reviewer resolves by hand must not read as
    held afterwards. Submitting the pick's own URL is an approval by other
    means; any other URL, or a dismissal, supersedes it.
    """
    from core import report_queue

    if flag.hunt_status not in report_queue.HELD_STATUSES:
        return
    pick = report_queue.held_pick(flag)
    if pick is None:
        return
    if report_url and report_queue.rejection_key(pick.get('url', '')) == report_queue.rejection_key(report_url):
        pick['jev_verdict'] = 'queued'
        return
    pick['jev_verdict'] = verdict


class NewsReportFlagViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Superuser-only ViewSet for news releases flagged as potential
    technical reports (NI 43-101 / PEA / PFS / DFS / MRE / etc.).
    """
    permission_classes = [IsAuthenticated]
    serializer_class = None
    queryset = None

    def get_queryset(self):
        from core.models import NewsReportFlag

        if not self.request.user.is_superuser:
            return NewsReportFlag.objects.none()

        qs = NewsReportFlag.objects.all().select_related(
            'news_release__company',
            'reviewed_by',
            'processing_job',
        ).defer('news_release__search_vector')

        # status filter only applies to list; detail actions must reach any row
        if self.action == 'list':
            status_filter = self.request.query_params.get('status', 'pending')
            if status_filter:
                qs = qs.filter(status=status_filter)
            # A reviewed flag is looked up by when it was decided (the page's
            # Done tab: "did the report I submitted yesterday run?"); pending
            # ones keep the model's order, newest flag first.
            # The id breaks a tie: two flags made in one instant (a hunt's
            # batch) share `flagged_at`, and the order between them was the
            # database's (a full-suite run of 2026-12-08 failed on it).
            if status_filter and status_filter != 'pending':
                qs = qs.order_by('-reviewed_at', '-id')
            else:
                qs = qs.order_by('-flagged_at', '-id')
            # ?job=failed: the flags `reopen` accepts, whatever status was
            # asked for.
            if self.request.query_params.get('job') == 'failed':
                from django.db.models import Q
                qs = qs.filter(status='reviewed_processed').filter(
                    Q(processing_job__isnull=True)
                    | Q(processing_job__status__in=DEAD_JOB_STATUSES))

        return qs

    def list(self, request, *args, **kwargs):
        flags = self.get_queryset()
        # `limit` is optional: without it every row of the status, as before.
        try:
            limit = int(request.query_params.get('limit', 0))
        except (TypeError, ValueError):
            limit = 0
        if limit > 0:
            flags = flags[:min(limit, LIST_LIMIT_MAX)]
        flags = list(flags)
        # Pending flags are the page's cards: each shortlist row is told
        # whether a job already holds its address (jobs_on_file).
        on_file = {}
        hosts = None
        cards = request.query_params.get('status', 'pending') == 'pending'
        if cards:
            from core import gpu_fetch
            hosts = gpu_fetch.company_domains()
            from mcp_servers.report_hunter import canonical_document_url
            on_file = jobs_on_file({
                canonical_document_url(cand.get('url') or '')
                for flag in flags for cand in (flag.candidates or [])
                if isinstance(cand, dict)} - {''})
        data = []
        for flag in flags:
            company = flag.news_release.company
            job = flag.processing_job
            data.append({
                'id': flag.id,
                'company_id': company.id,
                'company_name': company.name,
                'company_website': company.website or '',
                'news_release_id': flag.news_release.id,
                'news_title': flag.news_release.title,
                'news_url': flag.news_release.url,
                'news_date': flag.news_release.release_date,
                'detected_keywords': flag.detected_keywords,
                'status': flag.status,
                'flagged_at': flag.flagged_at,
                'reviewed_by': flag.reviewed_by.username if flag.reviewed_by else None,
                'reviewed_at': flag.reviewed_at,
                'review_notes': flag.review_notes,
                'report_url': flag.report_url,
                'report_type': flag.report_type,
                # What a submission with no type would be filed as; the
                # page's "Submit a URL or PDF" form opens on it.
                'suggested_report_type': default_report_type(flag),
                # Automated hunt for the actual report document. The flag points
                # at the announcement; these are the candidates found on the
                # company's site, ranked, so review is a click rather than a
                # manual search. See mcp_servers/report_hunter.py.
                'document_category': flag.document_category,
                'project_name': flag.project_name,
                'hunt_status': flag.hunt_status,
                'hunt_attempts': flag.hunt_attempts,
                'last_hunt_at': flag.last_hunt_at,
                'next_hunt_at': flag.next_hunt_at,
                'expected_filing_by': flag.expected_filing_by,
                'candidates': _shortlist_with_jobs(flag.candidates, on_file, doubts=cards,
                                                   hosts=hosts),
                'processing_job': {
                    'id': job.id,
                    'status': job.status,
                    'document_type': job.document_type,
                    'progress_message': job.progress_message,
                    'error_message': job.error_message,
                    'chunks_created': job.chunks_created,
                    'created_at': job.created_at,
                    'completed_at': job.completed_at,
                } if job else None,
            })
        return Response(data)

    @action(detail=True, methods=['post'], url_path='process-report')
    def process_report(self, request, pk=None):
        """
        Body: { report_url: str, report_type?: 'ni43101'|'pea'|'pfs'|'dfs'|'mre'|'other',
                notes?: str }, or multipart with report_file (a PDF) in place
        of report_url. Without report_type the release's own headline decides
        (default_report_type).

        Creates a DocumentProcessingJob (picked up by the GPU orchestrator on its
        next poll) and links it to the flag. NI 43-101 / PEA / PFS / DFS map to
        the heavy-job types the orchestrator already handles; MRE / other map to
        'ni43101' so they go through the same docling pipeline.
        """
        from core.models import NewsReportFlag, DocumentProcessingJob

        flag = self.get_object()
        if flag.status != 'pending':
            return Response(
                {'error': 'This flag has already been reviewed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from mcp_servers.report_hunter import canonical_document_url
        # Canonical identity — cache-buster params (?v=...) change per page
        # render; keying jobs on the raw URL ingested the same PDF repeatedly.
        report_url = canonical_document_url((request.data.get('report_url') or '').strip())
        report_type = (request.data.get('report_type') or '').strip() or default_report_type(flag)
        notes = request.data.get('notes', 'Submitted for docling processing from news flag')

        # A report with no public URL arrives as a multipart 'report_file'
        # instead; it is stored under MEDIA_ROOT below and its /media/ URL
        # stands in for report_url, so the job path is the same either way
        # (core/report_uploads.py).
        from core import report_uploads
        upload = request.FILES.get('report_file')
        if upload:
            refused = report_uploads.problem(upload)
            if refused:
                return Response({'error': refused}, status=status.HTTP_400_BAD_REQUEST)
        else:
            if not report_url:
                return Response({'error': 'report_url or report_file is required'},
                                status=status.HTTP_400_BAD_REQUEST)
            safe, safe_reason = is_safe_url(report_url)
            if not safe:
                return Response(
                    {'error': f'report_url rejected by SSRF check: {safe_reason}'},
                    status=status.HTTP_400_BAD_REQUEST
                )

        valid_report_types = {choice[0] for choice in NewsReportFlag.REPORT_TYPE_CHOICES}
        if report_type not in valid_report_types:
            return Response(
                {'error': f'report_type must be one of {sorted(valid_report_types)}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Map our report_type -> DocumentProcessingJob.document_type. The GPU
        # orchestrator's HEAVY_JOB_TYPES already covers 'ni43101' and 'pea'; the
        # remaining types fall back to 'ni43101' so they share the same docling
        # pipeline (it's a generic technical-report processor).
        doc_type_map = {
            'ni43101': 'ni43101',
            'pea': 'pea',
            'pfs': 'ni43101',
            'dfs': 'ni43101',
            'mre': 'ni43101',
            'other': 'ni43101',
        }
        document_type = doc_type_map[report_type]

        saved_path = None
        try:
            from core import report_queue

            # Hashed before the transaction: it reads the whole upload, and
            # under the flag's row lock that held every other action on the
            # flag (another reviewer's decision, the hunt's approve_pick).
            file_digest = report_uploads.digest(upload) if upload else ''
            with transaction.atomic():
                flag, conflict = _locked_pending(flag.pk)
                if conflict:
                    return conflict
                if upload:
                    # Stored once the flag is known to be pending, under a
                    # lock on the file's hash: the same file stored before
                    # keeps its URL, so the job reuse below applies, and only
                    # a file this request stored is its to discard on failure.
                    path, report_url, stored = report_uploads.store(upload, file_digest)
                    saved_path = path if stored else None
                # Reuse an existing pending/processing/completed job for the
                # same URL — avoids duplicate GPU work when the same report is
                # submitted twice. The URL is not unique, so the live row wins
                # and creation is serialised per URL (report_queue).
                report_queue._lock_url(report_url)
                job = report_queue.existing_job(report_url, for_update=True)
                created = job is None
                if created:
                    job = DocumentProcessingJob.objects.create(
                        url=report_url,
                        document_type=document_type,
                        company_name=flag.news_release.company.name,
                        status='pending',
                        created_by=request.user,
                    )
                # A failed or cancelled job for this URL is dead: nothing
                # retries a terminal failure, and linking the flag to it would
                # mark the flag processed while no document ever arrives. The
                # reviewer just explicitly asked for this URL, so revive the
                # job rather than silently attaching a corpse.
                if not created and job.status in ('failed', 'cancelled'):
                    previous_status = job.status
                    job.status = 'pending'
                    job.document_type = document_type
                    job.error_message = ''
                    job.retry_count = 0
                    job.progress_message = (
                        f'Resubmitted by {request.user.username} from flag review '
                        f'(was {previous_status})'
                    )
                    job.started_at = None
                    job.completed_at = None
                    # Queued now, for the GPU orchestrator's 48-hour rule:
                    # with retry_count 0 and its first created_at, a revived
                    # job read as months overdue (2026-12-09).
                    job.queued_at = timezone.now()
                    job.save(update_fields=[
                        'status', 'document_type', 'error_message', 'retry_count',
                        'progress_message', 'started_at', 'completed_at', 'queued_at',
                    ])

                _supersede_held_pick(flag, 'superseded by manual submit', report_url)
                flag.mark_as_processed(
                    reviewer=request.user,
                    job=job,
                    report_url=report_url,
                    report_type=report_type,
                    notes=notes,
                )

            return Response({
                'message': 'Report submitted for processing',
                'flag_id': flag.id,
                'processing_job_id': job.id,
                'job_status': job.status,
                # False when the flag closed on a job that already held the
                # document, so the page does not say something was queued.
                'job_created': created,
            }, status=status.HTTP_201_CREATED)

        except Exception as e:
            logger.error(f"Error submitting report for flag {flag.id}: {e}")
            if saved_path:
                try:
                    with transaction.atomic():
                        report_uploads.discard(saved_path)
                except Exception as cleanup_error:
                    logger.error(f"Could not discard {saved_path}: {cleanup_error}")
            return Response(
                {'error': 'Failed to submit report. Please try again later.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'], url_path='dismiss')
    def dismiss_flag(self, request, pk=None):
        from core.models import NewsReportFlag  # noqa: F401

        flag = self.get_object()
        if flag.status != 'pending':
            return Response(
                {'error': 'This flag has already been reviewed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        notes = request.data.get('notes', 'Dismissed as false positive (report)')

        try:
            with transaction.atomic():
                flag, conflict = _locked_pending(flag.pk)
                if conflict:
                    return conflict
                _supersede_held_pick(flag, 'superseded by dismissal')
                flag.dismiss_as_false_positive(reviewer=request.user, notes=notes)
            return Response(
                {'message': 'Flag dismissed successfully', 'flag_id': flag.id},
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            logger.error(f"Error dismissing report-flag {flag.id}: {e}")
            return Response(
                {'error': 'Failed to dismiss flag. Please try again later.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'], url_path='approve-pick', permission_classes=[IsSuperUser])
    def approve_pick(self, request, pk=None):
        """
        Approve the Jev pick the nightly hunt held on this flag (hunt_status
        'awaiting_approval'). Body: { process_now?: bool } (default false).

        By default the flag becomes 'approved' and the 04:00 hunt queues the
        job on the nightly droplet: 200 with hunt_status 'approved'. With
        process_now (or on a flag already 'approved') it is queued at once
        through the same path an automatic queue takes
        (core/report_queue.py): 201 with the job. 409 with the reason when it
        cannot be queued, the flag back to awaiting approval; 400 for a flag
        that is not awaiting approval.
        """
        from core import report_queue
        try:
            flag_id = int(pk)
        except (TypeError, ValueError):
            return Response({'error': 'Invalid flag id'}, status=status.HTTP_400_BAD_REQUEST)
        raw = request.data.get('process_now', False) if hasattr(request, 'data') else False
        process_now = raw is True or str(raw).strip().lower() in ('1', 'true', 'yes')
        try:
            result = report_queue.approve_pick(flag_id, request.user, process_now=process_now)
        except Exception as e:
            logger.error(f"Error approving the Jev pick on report-flag {pk}: {e}")
            return Response({'error': 'Failed to approve the pick. Please try again later.'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        if result.refused:
            code = (status.HTTP_404_NOT_FOUND if result.error.endswith('not found')
                    else status.HTTP_400_BAD_REQUEST)
            return Response({'error': result.error}, status=code)
        if not result.ok:
            return Response({'error': f'Not queued: {result.error}', 'flag_id': flag_id,
                             'hunt_status': 'awaiting_approval'},
                            status=status.HTTP_409_CONFLICT)
        if result.deferred:
            return Response({
                'message': "Pick approved; it will be queued with tonight's hunt",
                'flag_id': flag_id,
                'hunt_status': 'approved',
                'report_url': result.url,
            }, status=status.HTTP_200_OK)
        return Response({
            'message': 'Pick approved and queued' if result.created
                       else 'Pick approved; the flag closed on the job already holding it',
            'flag_id': flag_id,
            'processing_job_id': result.job.id,
            'job_status': result.job.status,
            'job_created': result.created,
            'report_url': result.url,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='reject-pick', permission_classes=[IsSuperUser])
    def reject_pick(self, request, pk=None):
        """
        Body: { reason?: str }. Return a flag awaiting approval (or approved
        and not yet queued) to 'found'; its picked URL is never proposed for
        this flag again, and the next hunt crawls the flag.
        """
        from core import report_queue
        reason = request.data.get('reason', '') if hasattr(request, 'data') else ''
        try:
            flag_id = int(pk)
        except (TypeError, ValueError):
            return Response({'error': 'Invalid flag id'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = report_queue.reject_pick(flag_id, request.user,
                                              reason if isinstance(reason, str) else '')
        except Exception as e:
            logger.error(f"Error rejecting the Jev pick on report-flag {pk}: {e}")
            return Response({'error': 'Failed to reject the pick. Please try again later.'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        if result.refused:
            code = (status.HTTP_404_NOT_FOUND if result.error.endswith('not found')
                    else status.HTTP_400_BAD_REQUEST)
            return Response({'error': result.error}, status=code)
        return Response({'message': 'Pick rejected; the flag is back in review',
                         'flag_id': flag_id, 'rejected_url': result.url})

    @action(detail=True, methods=['post'], url_path='reopen', permission_classes=[IsSuperUser])
    def reopen(self, request, pk=None):
        """
        Put a flag back in review when the job it closed on will never
        deliver a document: the job failed, was cancelled, or is no longer on
        file. Until 2026-12-07 such a flag stayed 'Submitted for Processing'
        for good (job 9790: the company's certificate had expired, the
        download failed, and nothing on the page could reach flag 408 again).

        The flag comes back as the queue's Cancel returns one: pending, its
        shortlist intact, the job link and the report address cleared, with a
        dated note of what the job said. The job row is left as it is, so a
        nightly hunt that finds the same address again is stopped by the
        failed-job check and leaves the flag for a person
        (report_queue._conflict); submitting that address by hand revives the
        job, as process-report always has.

        400 for a flag that is not closed on a report, or whose job is
        pending, processing (cancel it on the Queue tab) or completed (undone
        with `manage.py audit_technical_corpus --apply --ids <document id>`).
        """
        from core import report_queue
        from core.models import DocumentProcessingJob

        try:
            flag_id = int(pk)
        except (TypeError, ValueError):
            return Response({'error': 'Invalid flag id'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                flag = report_queue._locked_flag(flag_id)
                if flag is None:
                    return Response({'error': f'Flag {flag_id} not found'},
                                    status=status.HTTP_404_NOT_FOUND)
                if flag.status != 'reviewed_processed':
                    return Response(
                        {'error': f'Flag {flag.id} is not closed on a report (status {flag.status})'},
                        status=status.HTTP_400_BAD_REQUEST)
                # Locked and read again: a submission of the same address for
                # another flag revives a failed job, and this must not reopen
                # a flag whose job has just gone back to the GPU.
                job = None
                if flag.processing_job_id:
                    job = (DocumentProcessingJob.objects.select_for_update()
                           .filter(pk=flag.processing_job_id).first())
                if job is not None and job.status not in DEAD_JOB_STATUSES:
                    if job.status == 'completed':
                        why = (f'job {job.id} processed its report. A processed report is undone '
                               f'with manage.py audit_technical_corpus --apply --ids <document id>, '
                               f'which reopens the flag as well')
                    else:
                        why = (f'job {job.id} is {job.status}. Cancel it on the Queue tab, which '
                               f'returns the flag to review')
                    return Response({'error': f'Flag {flag.id} was not reopened: {why}.'},
                                    status=status.HTTP_400_BAD_REQUEST)
                if job is None:
                    was = 'the job it closed on is no longer on file'
                else:
                    said = ' '.join((job.error_message or '').split())[:200]
                    was = f'job {job.id} {job.status}' + (f' ({said})' if said else '')
                flag.status = 'pending'
                flag.hunt_status = 'found' if flag.candidates else 'not_found'
                flag.processing_job = None
                flag.report_url = ''
                flag.report_type = ''
                flag.reviewed_by = None
                flag.reviewed_at = None
                report_queue._append_note(flag, f'Reopened by {request.user.username}: {was}.')
                flag.save(update_fields=[
                    'status', 'hunt_status', 'processing_job', 'report_url',
                    'report_type', 'reviewed_by', 'reviewed_at', 'review_notes',
                ])
            logger.info(f"[REPORT-FLAG] Flag {flag.id} reopened by {request.user.username}: {was}")
            return Response({'message': 'Flag reopened', 'flag_id': flag.id,
                             'hunt_status': flag.hunt_status})
        except Exception as e:
            logger.error(f"Error reopening report-flag {pk}: {e}")
            return Response({'error': 'Failed to reopen the flag. Please try again later.'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['get'], url_path='job-status')
    def job_status(self, request, pk=None):
        """
        Lightweight proxy for the linked DocumentProcessingJob so the admin page
        can poll progress without hitting a separate endpoint.
        """
        flag = self.get_object()
        job = flag.processing_job
        if not job:
            return Response({'status': None, 'detail': 'No processing job linked yet'})
        return Response({
            'id': job.id,
            'status': job.status,
            'progress_message': job.progress_message,
            'error_message': job.error_message,
            'chunks_created': job.chunks_created,
            'started_at': job.started_at,
            'completed_at': job.completed_at,
        })
