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
                          hunt's regex route (and Jev route with approval off),
                          approve_pick() and queue_approved_picks()
    hold_for_approval()   record a Jev pick on its flag as 'awaiting_approval'
    approve_pick()        re-check the held pick, then mark it 'approved' for
                          the nightly hunt, or queue it at once (process_now)
    queue_approved_picks() the hunt, at its start: queue every 'approved' pick
                          so the jobs ride the nightly droplet
    expire_stale_holds()  the hunt, at its start: a hold with no decision in
                          APPROVAL_HOLD_DAYS goes back to the crawl
    reject_pick()         mark the held pick rejected; approval_rejections()
                          hands it to the next hunt, which never offers that
                          URL for the flag again

DocumentProcessingJob.url is not unique (the admin batch-add checks nothing),
so a URL may have several rows: existing_job() picks the live one, and job
creation is serialised per URL with a Postgres advisory lock inside the
caller's transaction, so two approvals of one URL cannot both insert.
"""
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import urlparse

from django.db import connection, transaction
from django.utils import timezone

from core import report_decisions

logger = logging.getLogger(__name__)

# jev_verdict on a held pick; annotate() writes 'queued' for one queued at once.
AWAITING_VERDICT = 'awaiting approval'
# jev_verdict on a pick a superuser approved that the nightly hunt has yet to
# queue (approve_pick without process_now).
APPROVED_VERDICT = 'approved'

# hunt_status values of a flag holding a Jev pick: waiting for a decision, or
# approved and waiting for the nightly hunt to queue it. The hunt never
# re-crawls either, and nothing reopens them.
HELD_STATUSES = ('awaiting_approval', 'approved')

# A pick nobody approved or rejected in this many days is released by the
# hunt (expire_stale_holds): the flag goes back to the crawl, since the real
# report may have been posted while the wrong pick sat waiting.
APPROVAL_HOLD_DAYS = 21

# What hold_for_approval() changes beyond the hunt's own save fields.
HOLD_FIELDS = ['report_url', 'report_type', 'review_notes']

# Among several job rows for one URL, the live one wins: completed,
# processing and pending tie (newest first), then failed, cancelled last.
_JOB_STATUS_RANK = {'completed': 0, 'processing': 0, 'pending': 0, 'failed': 1, 'cancelled': 2}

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
    flag_changed: bool = False  # the flag left 'pending' under the caller: nothing written


@dataclass
class PickReview:
    """What approve_pick() / reject_pick() did."""
    ok: bool
    error: str = ''
    refused: bool = False       # not a flag awaiting approval: nothing was changed
    job: object = None
    created: bool = False
    url: str = ''
    deferred: bool = False      # approved; the nightly hunt queues it


@dataclass
class ApprovedOutcome:
    """What queue_approved_picks() did with one approved flag."""
    flag: object
    target: object
    pick: Dict
    approver: str
    outcome: Optional[PickOutcome] = None   # None when the re-check refused it
    reason: str = ''                        # why it went back to 'awaiting_approval'

    @property
    def queued(self) -> bool:
        return self.outcome is not None and self.outcome.queued


@dataclass
class ExpiredHold:
    """A hold expire_stale_holds() released."""
    flag: object
    url: str
    days: int
    bounced_on: Optional[date] = None   # approved, then sent back by the hunt


def report_type_for(target) -> str:
    from core.models import NewsReportFlag
    valid = {c[0] for c in NewsReportFlag.REPORT_TYPE_CHOICES}
    return target.report_type if target.report_type in valid else 'other'


def rejection_key(url: str) -> str:
    """
    The identity a rejected pick is remembered under, wider than the job key:
    scheme, a leading 'www.', host and path case, the fragment and a trailing
    slash are dropped on top of canonical_document_url's cache-buster strip.
    A site links one PDF as https://www.x.com/f.pdf on the release page and
    https://x.com/f.pdf on its reports page (New Pacific does both), and the
    canonical key told them apart, so a rejected file came back for the
    same flag under its twin URL.

    The rest of the query stays, as it does in the job key: on a download
    handler (/download?file=old.pdf) the query IS the document, and dropping
    it would reject every later file the handler serves for that flag.
    """
    from mcp_servers.report_hunter import canonical_document_url

    canonical = canonical_document_url(url or '')
    if not canonical:
        return ''
    try:
        p = urlparse(canonical)
    except Exception:  # noqa: BLE001 - an odd URL is still a key
        return canonical.lower()
    host = p.netloc.lower()
    if host.startswith('www.'):
        host = host[4:]
    key = f"{host}{p.path.lower().rstrip('/')}"
    return f'{key}?{p.query}' if p.query else key


def existing_job(url: str, for_update: bool = False):
    """
    The DocumentProcessingJob holding this exact URL, or None. The URL is not
    unique, so with several rows the live one wins (_JOB_STATUS_RANK), newest
    first among equals; get_or_create raised MultipleObjectsReturned on the
    same rows, and every approval of such a pick was a 500.
    for_update: lock the rows for the rest of the transaction.
    """
    from core.models import DocumentProcessingJob

    qs = DocumentProcessingJob.objects.filter(url=url)
    if for_update:
        qs = qs.select_for_update()
    rows = list(qs)
    if not rows:
        return None
    return min(rows, key=lambda job: (_JOB_STATUS_RANK.get(job.status, 1), -job.id))


def _lock_url(url: str) -> None:
    """
    Serialise job creation for one URL until the transaction ends (Postgres
    only). Two approvals of the same not-yet-queued URL each passed
    get_or_create's SELECT before either INSERT committed, so both made a
    job and both flags closed; the second now waits, finds the first's job
    and gets the other-flag conflict.
    """
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [url])


def _conflict(job, created: bool, flag, by_jev: bool) -> str:
    """
    Why the flag may not close on this job, or ''.

    The lookup matches on URL alone, so an existing FAILED or CANCELLED job
    comes back too, and linking the flag to it would close the flag as
    processed against a job nothing will ever run (terminal failures are not
    retried; the GPU never claims a cancelled row). The same for an existing
    job that holds an older document (the hunt's _report_job_conflict) and,
    for a Jev pick, one another flag already holds
    (report_decisions.job_conflict). The flag is left for a person instead.
    """
    if job is None:
        return ''
    if job.status in ('failed', 'cancelled'):
        return (f"existing job {job.id} for this URL is {job.status} "
                f"({(job.error_message or '')[:60]})")
    if created:
        # Made in this transaction for this flag: nothing else can hold it.
        return ''
    from core.tasks import _report_job_conflict
    conflict = _report_job_conflict(job, flag)
    if not conflict and by_jev:
        conflict = report_decisions.job_conflict(job, flag)
    return conflict


def inspect_pick(flag, candidate: Dict, *, by_jev: bool) -> PickOutcome:
    """queue_report_pick()'s lookup and checks with nothing created or saved."""
    from mcp_servers.report_hunter import canonical_document_url, find_variant_job

    url = canonical_document_url(candidate['url'])
    job = find_variant_job(url)
    variant = job is not None
    if not variant:
        job = existing_job(url)
    return PickOutcome(url, job, False, variant, _conflict(job, False, flag, by_jev))


def queue_report_pick(flag, target, candidate: Dict, *, company_name: str, by_jev: bool, notes: str,
                      reviewer=None, save_fields=None) -> PickOutcome:
    """
    Queue `candidate` for the GPU, or close the flag on the job already
    holding it; on a conflict, change nothing on the flag and say why.

    Runs in its own transaction (or the caller's): the flag row is locked and
    must still be 'pending' (the hunt loaded it at the start of a run that
    can last an hour, and a reviewer may have submitted or dismissed it
    since), then job creation is serialised per URL and the job row locked
    before the checks, so a cancel of that job cannot slip between them and
    the link.

    save_fields: the hunt's own fields, written before mark_as_processed()
    saves the row (the hunt passes them; approval has none to add).
    """
    from core.models import DocumentProcessingJob
    from mcp_servers.report_hunter import canonical_document_url, find_variant_job

    # Jobs are keyed on the canonical URL: sites re-render cache-buster params
    # (?v=...) on every visit, and keying on the raw URL ingested the same PDF
    # once per variant.
    url = canonical_document_url(candidate['url'])
    with transaction.atomic():
        current = _locked_flag(flag.id)
        if current is None or current.status != 'pending':
            state = 'deleted' if current is None else current.status
            return PickOutcome(url, conflict=f'flag {flag.id} is no longer pending ({state})',
                               flag_changed=True)
        _lock_url(url)
        # A job made before the canonical keying keeps its raw cache-buster
        # URL, which an exact lookup misses, so the document was ingested
        # again: Goldstrike's report (#119) is on file only as job 4363
        # '...?v=090508', one of 97 completed jobs so stored on 2026-09-29. A
        # job found that way is treated as the existing job it is and goes
        # through the same checks.
        job = find_variant_job(url)
        variant = job is not None
        created = False
        if variant:
            # Re-read under lock: its status decides below.
            job = DocumentProcessingJob.objects.select_for_update().get(id=job.id)
            logger.info(f"[REPORT-PICK] Flag {flag.id}: {url[:90]} is on file as "
                        f"job {job.id} under {job.url[:120]}")
        else:
            job = existing_job(url, for_update=True)
        if job is None:
            job = DocumentProcessingJob.objects.create(
                url=url,
                document_type='pea' if target.report_type == 'pea' else 'ni43101',
                company_name=company_name,
                status='pending',
            )
            created = True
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
        f"/admin/news-flags-reports.{on_file}"))


def bounced_at(pick: Optional[Dict]) -> Optional[datetime]:
    """
    When the nightly hunt sent this approved pick back to awaiting approval
    (queue_approved_picks), or None. expire_stale_holds counts the hold
    from then, not from last_hunt_at.
    """
    raw = (pick or {}).get('bounced_at')
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


def held_pick(flag) -> Optional[Dict]:
    """
    The candidate hold_for_approval() recorded on the flag (awaiting a
    decision, or approved and waiting for the nightly hunt), or None.
    """
    for cand in flag.candidates or []:
        if (isinstance(cand, dict) and cand.get('jev_pick')
                and cand.get('jev_verdict') in (AWAITING_VERDICT, APPROVED_VERDICT)):
            return cand
    return None


def approval_rejections(candidates) -> Dict[str, Dict]:
    """
    {rejection_key: entry} for the documents a superuser rejected at
    approval, read from a flag's stored shortlist before the hunt rewrites
    it. The hunt drops every candidate with one of these keys before
    ranking, so neither the regex walk nor Jev sees them, and appends the
    entries (jev keys removed) to the new shortlist so the rejection survives
    every later hunt.
    """
    out = {}
    for cand in candidates or []:
        if isinstance(cand, dict) and cand.get('approval_rejected') and cand.get('url'):
            out[rejection_key(cand['url'])] = {
                k: v for k, v in cand.items() if k not in _JEV_KEYS}
    return out


def is_rejected(candidate: Dict, rejections: Dict[str, Dict]) -> bool:
    """The candidate is one of approval_rejections()'s documents, in any URL form."""
    return bool(rejections) and rejection_key((candidate or {}).get('url', '')) in rejections


def cancelled_urls() -> set:
    """Every cancelled job's URL, canonical: the hunt's cancelled-URL gate."""
    from core.models import DocumentProcessingJob
    from mcp_servers.report_hunter import canonical_document_url

    return {canonical_document_url(u) for u in DocumentProcessingJob.objects.filter(
        status='cancelled').values_list('url', flat=True)}


def _recheck(pick: Dict, target, cancelled: Optional[set] = None) -> str:
    """
    Why a held pick may no longer be queued, or ''. The stored fields are
    re-scored with the hunter as it stands and put through the same size,
    vintage, document-kind and cancelled-URL gates the hunt applied; no
    request is sent. A job cancelled for this URL since the hunt blocks it,
    as it would have blocked the hunt.

    cancelled: cancelled_urls(), loaded once by a caller rechecking many
    picks; looked up here when omitted.
    """
    from mcp_servers.report_hunter import score_candidate

    url = pick.get('url', '') or ''
    rescored = score_candidate({
        'url': url,
        'text': pick.get('text', ''),
        'source_page': pick.get('source_page', ''),
        'is_pdf': pick.get('is_pdf', '.pdf' in url.lower()),
        # A 0.0 is a server that answered Content-Length: 0, i.e. unknown.
        'size_mb': pick.get('size_mb') or None,
    }, target)
    rejected = cancelled if cancelled is not None else cancelled_urls()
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
    if flag.status != 'pending' or flag.hunt_status not in HELD_STATUSES:
        return PickReview(False, f'Flag {flag.id} is not awaiting approval (status {flag.status}, '
                                 f'hunt status {flag.hunt_status})', refused=True)
    return None


def _target_for(flag):
    from core.models import Project
    from mcp_servers.report_hunter import build_target

    company = flag.news_release.company
    project_names = list(Project.objects.filter(company_id=company.id)
                         .values_list('name', flat=True)[:40])  # the hunt's per-company cap
    return build_target(flag, project_names)


def _queue_held(flag, target, pick: Dict, *, approver: str, reviewer, queued_by: str) -> PickOutcome:
    """queue_report_pick() for a held pick, with the pick marked when it queues."""
    outcome = queue_report_pick(
        flag, target, pick, company_name=flag.news_release.company.name, by_jev=True,
        notes=f'{report_decisions.held_queue_note(pick)} Approved by {approver}{queued_by}.',
        reviewer=reviewer)
    if outcome.queued:
        pick['jev_verdict'] = 'queued'
        pick.setdefault('approved_by', approver)
        pick.setdefault('approved_at', timezone.now().isoformat(timespec='seconds'))
        flag.save(update_fields=['candidates'])
        logger.info(f"[REPORT-PICK] Flag {flag.id}: Jev pick approved by {approver}{queued_by}, "
                    f"job {outcome.job.id} ({'new' if outcome.created else outcome.job.status}) "
                    f"{outcome.url[:90]}")
    return outcome


def _back_to_awaiting(flag, pick: Optional[Dict], note: str) -> None:
    """The flag shows as awaiting approval on /admin/news-flags-reports again, with the reason."""
    flag.hunt_status = 'awaiting_approval'
    if pick is not None:
        pick['jev_verdict'] = AWAITING_VERDICT
    _append_note(flag, note)
    flag.save(update_fields=['hunt_status', 'candidates', 'review_notes'])


def approve_pick(flag_id: int, user, process_now: bool = False) -> PickReview:
    """
    Approve a held Jev pick. By default the flag is only marked 'approved'
    (PickReview.deferred): the nightly hunt queues it at its 04:00 start
    (queue_approved_picks), so the job rides the droplet the hunt pays for
    anyway; queued at 10:00 it spun up a droplet of its own for one report.
    process_now, or a flag already 'approved', queues it at once through
    queue_report_pick(), as the hunt would have with approval off, plus
    'Approved by <username>' and the approver as reviewer.

    Either way the pick is re-checked first (_recheck and the existing-job
    checks, creating nothing), so a conflict is reported today, not found by
    the hunt tonight. When it cannot be queued the flag stays (or goes back
    to) awaiting approval with the reason appended to its notes.
    """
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
            target = _target_for(flag)
            reason = _recheck(pick, target)
            if not reason and not process_now and flag.hunt_status != 'approved':
                reason = inspect_pick(flag, pick, by_jev=True).conflict
                if not reason:
                    flag.hunt_status = 'approved'
                    flag.next_hunt_at = None
                    pick['jev_verdict'] = APPROVED_VERDICT
                    pick['approved_by'] = user.username
                    pick['approved_at'] = timezone.now().isoformat(timespec='seconds')
                    _append_note(flag, f"Approved by {user.username}; queued with the next nightly "
                                       f"hunt (04:00 ET). Use 'Process now' on /admin/news-flags-reports "
                                       f"to run it before then.")
                    flag.save(update_fields=['hunt_status', 'next_hunt_at', 'candidates',
                                             'review_notes'])
                    logger.info(f"[REPORT-PICK] Flag {flag.id}: Jev pick approved by {user.username}, "
                                f"queued with the next hunt: {flag.report_url[:90]}")
                    return PickReview(True, url=flag.report_url, deferred=True)
            if not reason:
                approver = pick.get('approved_by') or user.username
                outcome = _queue_held(
                    flag, target, pick, approver=approver, reviewer=user,
                    queued_by=(f', queued now by {user.username}' if approver != user.username else ''))
                if outcome.queued:
                    return PickReview(True, job=outcome.job, created=outcome.created, url=outcome.url)
                reason = outcome.conflict
        _back_to_awaiting(flag, pick if flag.hunt_status == 'approved' else None,
                          f'Approval by {user.username} did not queue the pick: {reason}. Still '
                          f'awaiting approval: reject it, or submit the right document on '
                          f'/admin/news-flags-reports.')
        logger.info(f"[REPORT-PICK] Flag {flag.id}: approval by {user.username} not queued: {reason}")
        return PickReview(False, reason, url=flag.report_url)


def queue_approved_picks(reviewer_lookup=None, cancelled: Optional[set] = None) -> List[ApprovedOutcome]:
    """
    Queue every pick approve_pick() deferred: the nightly hunt calls this at
    its start, before crawling, so the jobs go on the droplet the night's
    batch spins up. Each flag gets the same re-check and queue_report_pick()
    as 'process now', with the approver (by stored username) as reviewer. On
    a conflict the flag goes back to 'awaiting_approval' with the reason
    appended, so it shows on /admin/news-flags-reports again.

    reviewer_lookup(username) -> User or None; the default looks the name up.
    cancelled: cancelled_urls(), when the caller (the hunt) has it already.
    A pick sent back gets bounced_at, which restarts expire_stale_holds'
    clock for it.
    """
    from core.models import NewsReportFlag, User

    lookup = reviewer_lookup or (lambda name: User.objects.filter(username=name).first() if name else None)
    out = []
    ids = list(NewsReportFlag.objects.filter(status='pending', hunt_status='approved')
               .order_by('id').values_list('id', flat=True))
    # Once per run, not per flag; queue_report_pick() still re-checks the
    # matched job's status under its row lock.
    if cancelled is None:
        cancelled = cancelled_urls() if ids else set()
    for flag_id in ids:
        with transaction.atomic():
            flag = _locked_flag(flag_id)
            if flag is None or flag.status != 'pending' or flag.hunt_status != 'approved':
                continue
            pick = held_pick(flag)
            approver = (pick or {}).get('approved_by') or ''
            target = _target_for(flag)
            if pick is None:
                reason = 'no held Jev pick is recorded on the flag'
                outcome = None
            else:
                reason = _recheck(pick, target, cancelled)
                outcome = None
                if not reason:
                    outcome = _queue_held(flag, target, pick, approver=approver or '?',
                                          reviewer=lookup(approver), queued_by=', queued by the nightly hunt')
                    if outcome.queued:
                        out.append(ApprovedOutcome(flag, target, pick, approver, outcome))
                        continue
                    reason = outcome.conflict
            if pick is not None:
                # The note asks for a new decision on a hold that may already
                # be 20 days old: without this it was released the next night.
                pick['bounced_at'] = timezone.now().isoformat(timespec='seconds')
            _back_to_awaiting(flag, pick,
                              f'The nightly hunt did not queue the pick approved by {approver or "?"}: '
                              f'{reason}. Back to awaiting approval: approve it again, reject it, or '
                              f'submit the right document on /admin/news-flags-reports.')
            logger.warning(f"[REPORT-PICK] Flag {flag.id}: approved pick not queued by the hunt: {reason}")
            out.append(ApprovedOutcome(flag, target, pick or {}, approver, outcome, reason))
    return out


def expire_stale_holds(now=None) -> List[ExpiredHold]:
    """
    Release every hold with no decision in APPROVAL_HOLD_DAYS: the flag goes
    back to 'found' with one fresh attempt, so the hunt that calls this
    crawls it the same night. A held flag is otherwise dropped from every
    hunt, and a wrong pick nobody looked at left the real report (posted
    weeks later) unsearched for good. The pick is not marked rejected: Jev
    may propose it again, and the nightly digest keeps asking. A pick that
    was approved and then sent back by the hunt counts from that night
    (bounced_at), since a decision was made and a new one was asked for.
    """
    from core.models import NewsReportFlag

    now = now or timezone.now()
    cutoff = now - timedelta(days=APPROVAL_HOLD_DAYS)
    out = []
    ids = list(NewsReportFlag.objects.filter(
        status='pending', hunt_status='awaiting_approval', last_hunt_at__lte=cutoff,
    ).order_by('id').values_list('id', flat=True))
    for flag_id in ids:
        with transaction.atomic():
            flag = _locked_flag(flag_id)
            if (flag is None or flag.status != 'pending' or flag.hunt_status != 'awaiting_approval'
                    or not flag.last_hunt_at or flag.last_hunt_at > cutoff):
                continue
            pick = held_pick(flag)
            bounced = bounced_at(pick)
            if bounced is not None and bounced > cutoff:
                continue
            url = pick['url'] if pick is not None else flag.report_url
            days = (now - flag.last_hunt_at).days
            if pick is not None:
                pick['jev_verdict'] = f'expired: no decision in {APPROVAL_HOLD_DAYS} days'
            flag.hunt_status = 'found'
            flag.hunt_attempts = 0
            flag.next_hunt_at = None
            flag.report_url = ''
            flag.report_type = ''
            held = (f"was held {days} days: approved, sent back by the nightly hunt on {bounced.date()}, "
                    f"and no decision since" if bounced else f"was held {days} days with no decision")
            _append_note(flag, f"Jev's pick {url or '(none recorded)'} {held}; released to the hunt, "
                               f"which crawls the flag again tonight.")
            flag.save(update_fields=['candidates', 'hunt_status', 'hunt_attempts', 'next_hunt_at',
                                     'report_url', 'report_type', 'review_notes'])
            logger.info(f"[REPORT-PICK] Flag {flag.id}: hold expired after {days} days: {url[:90]}")
            out.append(ExpiredHold(flag, url, days, bounced.date() if bounced else None))
    return out


def reject_pick(flag_id: int, user, reason: str = '') -> PickReview:
    """
    Return a held flag (awaiting approval, or approved and not yet queued) to
    'found' with its pick marked rejected, so the hunt and Jev never propose
    that URL for this flag again (approval_rejections). Other flags are
    unaffected: the same file may be the right report for a different
    release. hunt_attempts goes back to 0 and next_hunt_at is cleared, so
    the very next hunt crawls the flag: with the attempts left as they were,
    a rejection after the filing window had closed was marked 'exhausted'
    without a crawl.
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
        flag.hunt_attempts = 0
        flag.next_hunt_at = None
        flag.report_url = ''
        flag.report_type = ''
        _append_note(flag, f"Jev's pick {url or '(none recorded)'} rejected by {user.username}"
                           + (f': {reason}' if reason else '')
                           + '. It will not be proposed for this flag again.')
        flag.save(update_fields=['candidates', 'hunt_status', 'hunt_attempts', 'next_hunt_at',
                                 'report_url', 'report_type', 'review_notes'])
        logger.info(f"[REPORT-PICK] Flag {flag.id}: Jev pick rejected by {user.username}: {url[:90]}")
        return PickReview(True, url=url)
