"""
Queue a technical-report pick, or close its flag on the job that already
holds the document: the one path the nightly hunt and a superuser's approval
of a held Jev pick both go through.

hunt_technical_reports_task (core/tasks.py) did this inline until
2026-09-29, when the owner decided a pick only Jev made waits for approval
(JEV['REPORT_PICK_REQUIRE_APPROVAL']): an auto-queued job runs within minutes
of the 04:00 hunt, so the morning digest arrived too late to stop a wrong
one. Approving must then end in exactly the state an automatic queue leaves:
the same job lookup (cache-buster variants included), the same existing-job
checks, the same flag fields and note. So that logic lives here once:

    inspect_pick()        the checks alone, creating nothing: the hunt, before
                          it holds a Jev pick for approval
    queue_report_pick()   the checks, then the job and the closed flag: the
                          hunt's regex route (and Jev route with approval off)
                          and approve_pick()
    hold_for_approval()   record a Jev pick on its flag as 'awaiting_approval'
    approve_pick()        re-check the held pick, then queue_report_pick()
    reject_pick()         mark the held pick rejected; approval_rejections()
                          hands it to the next hunt, which never offers that
                          URL for the flag again
"""
import logging
from dataclasses import dataclass
from typing import Dict, Optional

from django.db import transaction
from django.utils import timezone

from core import report_decisions

logger = logging.getLogger(__name__)

# jev_verdict on a held pick; annotate() writes 'queued' for one queued at once.
AWAITING_VERDICT = 'awaiting approval'

# What hold_for_approval() changes beyond the hunt's own save fields.
HOLD_FIELDS = ['report_url', 'report_type', 'review_notes']

# Keys the hunt writes on a candidate for Jev (report_decisions.annotate() and
# hold_for_approval()). A rejected entry carried into the next hunt's
# shortlist drops them, so it is not read as that hunt's pick.
_JEV_KEYS = ('jev_pick', 'jev_probability', 'jev_confidence', 'jev_model', 'jev_verdict',
             'jev_rank', 'jev_options', 'jev_gates_passed', 'jev_existing_job')


@dataclass
class PickOutcome:
    url: str                    # canonical document URL, the job's key
    job: object = None          # DocumentProcessingJob found or created; None if neither
    created: bool = False
    variant: bool = False       # found under a cache-buster variant of url
    conflict: str = ''          # why the flag may not close on job; '' when it may
    queued: bool = False        # the flag is now closed on job


@dataclass
class PickReview:
    """What approve_pick() / reject_pick() did."""
    ok: bool
    error: str = ''
    refused: bool = False       # not a flag awaiting approval: nothing was changed
    job: object = None
    created: bool = False
    url: str = ''


def report_type_for(target) -> str:
    from core.models import NewsReportFlag
    valid = {c[0] for c in NewsReportFlag.REPORT_TYPE_CHOICES}
    return target.report_type if target.report_type in valid else 'other'


def _conflict(job, created: bool, flag, by_jev: bool) -> str:
    """
    Why the flag may not close on this job, or ''.

    get_or_create matches on URL alone, so an existing FAILED job comes back
    too, and linking the flag to it would close the flag as processed against
    a job nothing will ever run (terminal failures are not retried). The same
    for an existing job that holds an older document (the hunt's
    _report_job_conflict) and, for a Jev pick, one another flag already holds
    (report_decisions.job_conflict). The flag is left for a person instead.
    """
    if job is None:
        return ''
    if job.status == 'failed':
        return (f"existing job {job.id} for this URL is failed "
                f"({(job.error_message or '')[:60]})")
    if created:
        return ''
    from core.tasks import _report_job_conflict
    conflict = _report_job_conflict(job, flag)
    if not conflict and by_jev:
        conflict = report_decisions.job_conflict(job, flag)
    return conflict


def inspect_pick(flag, candidate: Dict, *, by_jev: bool) -> PickOutcome:
    """queue_report_pick()'s lookup and checks with nothing created or saved."""
    from core.models import DocumentProcessingJob
    from mcp_servers.report_hunter import canonical_document_url, find_variant_job

    url = canonical_document_url(candidate['url'])
    job = find_variant_job(url)
    variant = job is not None
    if not variant:
        job = DocumentProcessingJob.objects.filter(url=url).first()
    return PickOutcome(url, job, False, variant, _conflict(job, False, flag, by_jev))


def queue_report_pick(flag, target, candidate: Dict, *, company_name: str, by_jev: bool, notes: str,
                      reviewer=None, save_fields=None) -> PickOutcome:
    """
    Queue `candidate` for the GPU, or close the flag on the job already
    holding it; on a conflict, change nothing on the flag and say why.

    save_fields: the hunt's own fields, written before mark_as_processed()
    saves the row (the hunt passes them; approval has none to add).
    """
    from core.models import DocumentProcessingJob
    from mcp_servers.report_hunter import canonical_document_url, find_variant_job

    # Jobs are keyed on the canonical URL: sites re-render cache-buster params
    # (?v=...) on every visit, and keying on the raw URL ingested the same PDF
    # once per variant.
    url = canonical_document_url(candidate['url'])
    # A job made before the canonical keying keeps its raw cache-buster URL,
    # which get_or_create below misses, so the document was ingested again:
    # Goldstrike's report (#119) is on file only as job 4363 '...?v=090508',
    # one of 97 completed jobs so stored on 2026-09-29. A job found that way
    # is treated as the existing job it is and goes through the same checks.
    job = find_variant_job(url)
    variant = job is not None
    created = False
    if variant:
        logger.info(f"[REPORT-PICK] Flag {flag.id}: {url[:90]} is on file as "
                    f"job {job.id} under {job.url[:120]}")
    else:
        job, created = DocumentProcessingJob.objects.get_or_create(
            url=url,
            defaults={
                'document_type': 'pea' if target.report_type == 'pea' else 'ni43101',
                'company_name': company_name,
                'status': 'pending',
            },
        )
    conflict = _conflict(job, created, flag, by_jev)
    if conflict:
        return PickOutcome(url, job, created, variant, conflict)
    flag.hunt_status = 'auto_queued'
    flag.next_hunt_at = None
    if save_fields:
        # mark_as_processed saves the row, so the hunt fields are written
        # first and the review fields ride along with it.
        flag.save(update_fields=save_fields)
    flag.mark_as_processed(
        reviewer=reviewer,
        job=job,
        report_url=url,
        report_type=report_type_for(target),
        notes=notes,
    )
    return PickOutcome(url, job, created, variant, '', queued=True)


def _append_note(flag, text: str) -> None:
    note = f'[{timezone.localdate()}] {text}'
    flag.review_notes = f'{flag.review_notes}\n{note}' if flag.review_notes else note


def hold_for_approval(flag, target, candidate: Dict, decision, outcome: PickOutcome) -> None:
    """
    Record a Jev pick that cleared every gate on its flag instead of queueing
    it. The caller saves (its fields plus HOLD_FIELDS). Everything approval
    needs to rebuild the automatic queue note rides on the candidate, since
    the in-memory decision is gone by then.
    """
    pick = decision.pick
    candidate['jev_verdict'] = AWAITING_VERDICT
    candidate['jev_rank'] = pick.index + 1
    candidate['jev_options'] = pick.options
    candidate['jev_gates_passed'] = list(decision.passed)
    if outcome.job is not None:
        candidate['jev_existing_job'] = outcome.job.id
    flag.hunt_status = 'awaiting_approval'
    flag.report_url = outcome.url
    flag.report_type = report_type_for(target)
    on_file = (f' Job {outcome.job.id} ({outcome.job.status}) already holds it, so approving closes '
               f'the flag on that job.' if outcome.job is not None else
               ' Approving creates a new GPU job.')
    _append_note(flag, (
        f"Awaiting approval: Jev's pick (confidence {pick.confidence:.2f}, candidate {pick.index + 1} "
        f"of {pick.options}; no candidate passed the regex gates, score {candidate.get('score')}) "
        f"cleared every gate. A Jev-only pick is not queued until a superuser approves it on "
        f"/admin/document-queue.{on_file}"))


def held_pick(flag) -> Optional[Dict]:
    """The candidate hold_for_approval() recorded on the flag, or None."""
    for cand in flag.candidates or []:
        if isinstance(cand, dict) and cand.get('jev_pick') and cand.get('jev_verdict') == AWAITING_VERDICT:
            return cand
    return None


def approval_rejections(candidates) -> Dict[str, Dict]:
    """
    {canonical URL: entry} for the documents a superuser rejected at approval,
    read from a flag's stored shortlist before the hunt rewrites it. The hunt
    drops these URLs before ranking, so neither the regex walk nor Jev sees
    them, and appends the entries (jev keys removed) to the new shortlist so
    the rejection survives every later hunt.
    """
    from mcp_servers.report_hunter import canonical_document_url

    out = {}
    for cand in candidates or []:
        if isinstance(cand, dict) and cand.get('approval_rejected') and cand.get('url'):
            out[canonical_document_url(cand['url'])] = {
                k: v for k, v in cand.items() if k not in _JEV_KEYS}
    return out


def _recheck(pick: Dict, target) -> str:
    """
    Why a held pick may no longer be queued, or ''. The stored fields are
    re-scored with the hunter as it stands and put through the same size,
    vintage, document-kind and cancelled-URL gates the hunt applied; no
    request is sent. A job cancelled for this URL since the hunt blocks it,
    as it would have blocked the hunt.
    """
    from core.models import DocumentProcessingJob
    from mcp_servers.report_hunter import canonical_document_url, score_candidate

    url = pick.get('url', '') or ''
    rescored = score_candidate({
        'url': url,
        'text': pick.get('text', ''),
        'source_page': pick.get('source_page', ''),
        'is_pdf': pick.get('is_pdf', '.pdf' in url.lower()),
        # A 0.0 is a server that answered Content-Length: 0, i.e. unknown.
        'size_mb': pick.get('size_mb') or None,
    }, target)
    rejected = {canonical_document_url(u) for u in DocumentProcessingJob.objects.filter(
        status='cancelled').values_list('url', flat=True)}
    failures = report_decisions.gate_failures(rescored, target, rejected)
    size = report_decisions.size_failure(rescored)
    if size:
        failures.append(size)
    return '; '.join(failures)


def _locked_flag(flag_id):
    from core.models import NewsReportFlag
    return NewsReportFlag.objects.select_for_update().filter(id=flag_id).first()


def _refusal(flag, flag_id) -> Optional[PickReview]:
    if flag is None:
        return PickReview(False, f'Flag {flag_id} not found', refused=True)
    if flag.status != 'pending' or flag.hunt_status != 'awaiting_approval':
        return PickReview(False, f'Flag {flag.id} is not awaiting approval (status {flag.status}, '
                                 f'hunt status {flag.hunt_status})', refused=True)
    return None


def approve_pick(flag_id: int, user) -> PickReview:
    """
    Queue a held Jev pick through queue_report_pick(), as the hunt would have
    with approval off, plus 'Approved by <username>' and the approver as
    reviewer. When it cannot be queued the flag stays awaiting approval with
    the reason appended to its notes.
    """
    from core.models import Project
    from mcp_servers.report_hunter import build_target

    with transaction.atomic():
        # Locked: a double click, or two reviewers, must not queue it twice.
        flag = _locked_flag(flag_id)
        refused = _refusal(flag, flag_id)
        if refused:
            return refused
        pick = held_pick(flag)
        if pick is None:
            reason = 'no held Jev pick is recorded on the flag'
        else:
            company = flag.news_release.company
            project_names = list(Project.objects.filter(company_id=company.id)
                                 .values_list('name', flat=True)[:40])  # the hunt's per-company cap
            target = build_target(flag, project_names)
            reason = _recheck(pick, target)
            if not reason:
                outcome = queue_report_pick(
                    flag, target, pick, company_name=company.name, by_jev=True,
                    notes=f'{report_decisions.held_queue_note(pick)} Approved by {user.username}.',
                    reviewer=user)
                if outcome.queued:
                    pick['jev_verdict'] = 'queued'
                    pick['approved_by'] = user.username
                    pick['approved_at'] = timezone.now().isoformat(timespec='seconds')
                    flag.save(update_fields=['candidates'])
                    logger.info(f"[REPORT-PICK] Flag {flag.id}: Jev pick approved by {user.username}, "
                                f"job {outcome.job.id} ({'new' if outcome.created else outcome.job.status}) "
                                f"{outcome.url[:90]}")
                    return PickReview(True, job=outcome.job, created=outcome.created, url=outcome.url)
                reason = outcome.conflict
        _append_note(flag, f'Approval by {user.username} did not queue the pick: {reason}. Still '
                           f'awaiting approval: reject it, or submit the right document on '
                           f'/admin/news-flags-reports.')
        flag.save(update_fields=['review_notes'])
        logger.info(f"[REPORT-PICK] Flag {flag.id}: approval by {user.username} not queued: {reason}")
        return PickReview(False, reason, url=flag.report_url)


def reject_pick(flag_id: int, user, reason: str = '') -> PickReview:
    """
    Return a held flag to 'found' with its pick marked rejected, so the hunt
    and Jev never propose that URL for this flag again (approval_rejections).
    Other flags are unaffected: the same file may be the right report for a
    different release.
    """
    reason = (reason or '').strip()[:300]
    with transaction.atomic():
        flag = _locked_flag(flag_id)
        refused = _refusal(flag, flag_id)
        if refused:
            return refused
        pick = held_pick(flag)
        if pick is None and flag.report_url:
            # Nothing marked on the shortlist; record the URL the flag holds.
            pick = {'url': flag.report_url}
            flag.candidates = list(flag.candidates or []) + [pick]
        url = pick['url'] if pick is not None else ''
        if pick is not None:
            pick['approval_rejected'] = True
            pick['rejected_by'] = user.username
            pick['rejected_at'] = timezone.now().isoformat(timespec='seconds')
            if reason:
                pick['rejected_reason'] = reason
            pick['jev_verdict'] = f'rejected by {user.username}' + (f': {reason}' if reason else '')
        flag.hunt_status = 'found'
        flag.report_url = ''
        flag.report_type = ''
        _append_note(flag, f"Jev's pick {url or '(none recorded)'} rejected by {user.username}"
                           + (f': {reason}' if reason else '')
                           + '. It will not be proposed for this flag again.')
        flag.save(update_fields=['candidates', 'hunt_status', 'report_url', 'report_type',
                                 'review_notes'])
        logger.info(f"[REPORT-PICK] Flag {flag.id}: Jev pick rejected by {user.username}: {url[:90]}")
        return PickReview(True, url=url)
