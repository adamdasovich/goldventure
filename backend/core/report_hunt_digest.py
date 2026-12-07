"""
Morning digest of the nightly report hunt: the Jev picks waiting for approval,
and the flags it auto-queued.

Since c06 (commit c75eb92) the hunt can pick a report with Jev when no
candidate passes the regex gates. The morning audit (c17) only reverts an
ingestion that reads as the wrong kind of document; a genuine report tied to
the wrong event passes it. This digest was meant to let a person cancel a
wrong pick before the GPU ran it, but an auto-queued job runs within minutes
of the 04:00 hunt, long before the email is read. Since 2026-09-29 a Jev-only
pick is held for approval instead (JEV['REPORT_PICK_REQUIRE_APPROVAL'],
core/report_queue.py), and the digest lists those picks first, apart from the
auto-queued jobs, which have usually run by the time it arrives.

hunt_technical_reports_task builds one entry per flag with entry() (held
tonight, approved and queued tonight, auto-queued), held_entry() for every
pick still waiting from an earlier night, and expired_entry() for a hold it
released; notifications.send_report_hunt_digest formats and sends them. No
entries, no email.
"""
from datetime import date
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from django.conf import settings
from django.utils import timezone
from django.utils.html import escape


def entry(flag, company, target, candidate: Dict, job, job_created: bool, job_variant: bool,
          decision=None, awaiting: bool = False, approved_by: str = '') -> Dict:
    """
    What the digest says about one flag. Plain values only.

    awaiting: a Jev pick held for approval; job is then the job that already
    holds the document, or None when approving would create one.
    approved_by: a pick approved earlier and queued by this run; Jev's
    confidence, rank and gates are then read from the candidate, where
    hold_for_approval() stored them (the decision is long gone).
    """
    pick = decision.pick if decision is not None else None
    by_jev = pick is not None or bool(candidate.get('jev_pick'))
    if pick is not None:
        confidence, rank, options = round(pick.confidence, 2), (
            pick.index + 1 if pick.index is not None else None), pick.options
        gates = list(decision.passed)
    elif by_jev:
        raw = candidate.get('jev_confidence')
        confidence = round(float(raw), 2) if raw is not None else None
        rank, options = candidate.get('jev_rank'), candidate.get('jev_options')
        gates = list(candidate.get('jev_gates_passed') or [])
    else:
        confidence = rank = options = None
        gates = []
    return {
        'flag_id': flag.id,
        'company': company.name,
        'title': (target.title or '')[:200],
        'release_date': str(target.release_date) if target.release_date else '',
        'project': target.project or '',
        'report_type': target.report_type or '',
        'url': candidate.get('url', ''),
        'size_mb': candidate.get('size_mb'),
        'score': candidate.get('score'),
        'score_reasons': list(candidate.get('score_reasons', []))[:6],
        'job_id': job.id if job is not None else None,
        'job_created': bool(job_created),
        'job_status': job.status if job is not None else '',
        # The job was found under a cache-buster variant of the URL
        # (report_hunter.find_variant_job), not created or matched exactly.
        'job_url': job.url if (job is not None and job_variant) else '',
        'by_jev': by_jev,
        'confidence': confidence,
        'rank': rank,
        'options': options,
        'gates_passed': gates,
        'awaiting': bool(awaiting),
        'approved_by': approved_by or '',
    }


def _flag_head(flag) -> Dict:
    news = flag.news_release
    return {
        'flag_id': flag.id,
        'company': news.company.name,
        'title': (news.title or '')[:200],
        'release_date': str(news.release_date) if news.release_date else '',
    }


def _local_date(moment) -> Optional[date]:
    """The Toronto date of a stored instant (a naive one is taken as it is)."""
    if not moment:
        return None
    return moment.date() if timezone.is_naive(moment) else timezone.localtime(moment).date()


def held_entry(flag, today: date) -> Dict:
    """
    A flag still holding a pick from an earlier night: awaiting a decision,
    or approved and not yet queued. Held since the hunt that held it
    (last_hunt_at, which no later hunt touches while it waits); bounced_on
    is the night the hunt sent an approved pick back.
    """
    from core import report_queue

    pick = report_queue.held_pick(flag) or {}
    # Toronto's day, like `today`: the UTC date is a day ahead from 7 or 8 PM
    # ET, and a hold then read one day short (2026-11-24).
    since = _local_date(flag.last_hunt_at)
    bounced = report_queue.bounced_at(pick)
    return dict(_flag_head(flag), **{
        'still': True,
        'hunt_status': flag.hunt_status,
        'url': flag.report_url or pick.get('url', ''),
        'size_mb': pick.get('size_mb'),
        'confidence': round(float(pick['jev_confidence']), 2) if pick.get('jev_confidence') else None,
        'approved_by': pick.get('approved_by', '') if flag.hunt_status == 'approved' or bounced else '',
        'held_since': str(since) if since else '',
        'days_held': (today - since).days if since else None,
        'bounced_on': str(_local_date(bounced)) if bounced else '',
    })


def expired_entry(flag, url: str, days: int, bounced_on: Optional[date] = None) -> Dict:
    """A hold the hunt released after report_queue.APPROVAL_HOLD_DAYS."""
    return dict(_flag_head(flag), expired=True, url=url, days_held=days,
                bounced_on=str(bounced_on) if bounced_on else '')


def _file(url: str) -> str:
    try:
        return unquote(urlparse(url).path.rsplit('/', 1)[-1]) or url
    except Exception:  # noqa: BLE001 - a display name, never worth failing on
        return url


# What an existing job's status means for the flag closed on it. 'No GPU run'
# is true only once the job is done: a pending job is still waiting for the
# GPU, and a processing one is on it now.
_EXISTING_JOB_STATE = {
    'pending': 'the job is still waiting for the GPU',
    'processing': 'the job is running on the GPU now',
}


def _job_line(e: Dict) -> str:
    if e['job_created']:
        return f"Job {e['job_id']}: new, pending for the GPU."
    where = (f" It is stored under the cache-buster URL {e['job_url']}." if e['job_url'] else '')
    state = _EXISTING_JOB_STATE.get(e['job_status'])
    return (f"Job {e['job_id']}: already on file ({e['job_status']}); the flag closed on it"
            + (f"; {state}." if state else " with no GPU run.") + where)


def _awaiting_job_line(e: Dict) -> str:
    if not e.get('job_id'):
        return 'Approving creates a new job for the GPU.'
    where = (f" It is stored under the cache-buster URL {e['job_url']}." if e['job_url'] else '')
    state = _EXISTING_JOB_STATE.get(e['job_status'])
    return (f"Job {e['job_id']} already holds this document ({e['job_status']}); approving closes "
            f"the flag on it" + (f", and {state}." if state else " with no GPU run.") + where)


def _describe(lines: List[str], e: Dict) -> None:
    size = f"{e['size_mb']:.1f} MB" if e['size_mb'] else 'size unknown'
    lines.append(f"#{e['flag_id']} {e['company']}: {e['title']}"
                 + (f" ({e['release_date']})" if e['release_date'] else ''))
    detail = ', '.join(x for x in (e['project'] and f"project {e['project']}",
                                   e['report_type'] and f"report type {e['report_type']}") if x)
    if detail:
        lines.append(f"  {detail}")
    lines.append(f"  Document: {_file(e['url'])} ({size})")
    lines.append(f"  {e['url']}")
    if e['by_jev']:
        # Every pick reaching here carries these today (hold_for_approval()
        # writes rank and options); one that is missing is left out, not
        # printed as None.
        known = ', '.join(x for x in (
            e['confidence'] is not None and f"confidence {e['confidence']:.2f}",
            e['rank'] is not None and f"candidate {e['rank']}"
            + (f" of {e['options']}" if e['options'] else '')) if x)
        lines.append(f"  JEV PICK: {known + '; ' if known else ''}no candidate passed the regex gates.")
        lines.append('  Gates passed: ' + '; '.join(e['gates_passed']))
    else:
        lines.append(f"  Regex pick, score {e['score']}: " + '; '.join(e['score_reasons']))


def _still_line(e: Dict) -> str:
    days = e.get('days_held')
    held = (f"held {days} day{'s' if days != 1 else ''} (since {e['held_since']})" if days is not None
            else 'held since an earlier night')
    if e.get('hunt_status') == 'approved':
        return f"  {held}; approved by {e.get('approved_by') or '?'}, queued with the next hunt."
    if e.get('bounced_on'):
        return (f"  {held}; approved by {e.get('approved_by') or '?'}, sent back on {e['bounced_on']} "
                f"when the hunt could not queue it (reason in the flag's notes); no decision since.")
    return f"  {held}, no decision yet."


def format_digest(entries: List[Dict], stats: Optional[Dict] = None,
                  day: Optional[date] = None) -> Tuple[str, str, str]:
    """
    (subject, plain text, html) for the night's held picks, the picks still
    waiting from earlier nights, approved picks queued, auto-queues and
    released holds.
    """
    from core.report_queue import APPROVAL_HOLD_DAYS

    day = day or date.today()
    site = getattr(settings, 'SITE_URL', 'https://juniorminingintelligence.com').rstrip('/')
    # One page since 2026-12-07: held picks are at the top of its first tab,
    # the GPU queue is its Queue tab (/admin/document-queue redirects there).
    review_page = f'{site}/admin/news-flags-reports'
    queue_page = f'{review_page}?tab=queue'
    awaiting = [e for e in entries if e.get('awaiting')]
    still = [e for e in entries if e.get('still')]
    expired = [e for e in entries if e.get('expired')]
    approved = [e for e in entries
                if e.get('approved_by') and not (e.get('awaiting') or e.get('still') or e.get('expired'))]
    queued = [e for e in entries
              if not (e.get('awaiting') or e.get('still') or e.get('expired') or e.get('approved_by'))]
    by_jev = sum(1 for e in queued if e['by_jev'])
    parts = []
    if awaiting:
        parts.append(f'{len(awaiting)} awaiting your approval')
    if still:
        parts.append(f'{len(still)} still waiting')
    if approved:
        parts.append(f'{len(approved)} approved and queued')
    if queued:
        parts.append(f"{len(queued)} auto-queued" + (f", {by_jev} on Jev's pick" if by_jev else ''))
    if expired:
        parts.append(f'{len(expired)} released after {APPROVAL_HOLD_DAYS} days')
    subject = f"Report hunt {day:%Y-%m-%d}: " + ', '.join(parts or ['nothing queued'])

    lines = [subject, '']
    if awaiting:
        lines.append(f"AWAITING YOUR APPROVAL ({len(awaiting)}): Jev picked these when no candidate "
                     f"passed the regex gates. Nothing is queued until you approve it.")
        lines.append('')
        for e in awaiting:
            _describe(lines, e)
            lines.append(f"  {_awaiting_job_line(e)}")
            lines.append(f"  Approve or reject: {review_page}")
            lines.append('')
    if still:
        lines.append(f"STILL AWAITING YOUR APPROVAL ({len(still)}): held from earlier nights. A hold "
                     f"with no decision in {APPROVAL_HOLD_DAYS} days goes back to the hunt.")
        lines.append('')
        for e in still:
            size = f"{e['size_mb']:.1f} MB" if e.get('size_mb') else 'size unknown'
            lines.append(f"#{e['flag_id']} {e['company']}: {e['title']}"
                         + (f" ({e['release_date']})" if e['release_date'] else ''))
            lines.append(f"  Document: {_file(e['url'])} ({size})"
                         + (f"; Jev confidence {e['confidence']:.2f}" if e.get('confidence') else ''))
            lines.append(f"  {e['url']}")
            lines.append(_still_line(e))
            lines.append(f"  Approve or reject: {review_page}")
            lines.append('')
    if approved:
        lines.append(f"APPROVED PICKS QUEUED TONIGHT ({len(approved)}): approved earlier, queued at the "
                     f"start of this hunt so the job rides tonight's GPU droplet.")
        lines.append('')
        for e in approved:
            _describe(lines, e)
            lines.append(f"  Approved by {e['approved_by']}. {_job_line(e)}")
            lines.append('')
    if queued:
        lines.append(f"AUTO-QUEUED ({len(queued)}):")
        lines.append('')
        for e in queued:
            _describe(lines, e)
            lines.append(f"  {_job_line(e)}")
            lines.append('')
        # The GPU orchestrator polls every 60 s, so a job queued at 04:00 has
        # normally been processed hours before this is read.
        lines.append(f"An auto-queued job goes to the GPU within minutes of the hunt, so it has "
                     f"usually been processed before this email arrives. A job still pending can be "
                     f"cancelled at {queue_page}; a processed one is undone with "
                     f"manage.py audit_technical_corpus --apply --ids <document id>, which cancels "
                     f"the job, reopens the flag and deletes the document. "
                     f"Flags: {review_page}")
    if expired:
        lines.append('')
        lines.append(f"RELEASED AFTER {APPROVAL_HOLD_DAYS} DAYS WITHOUT A DECISION ({len(expired)}): "
                     f"back in the hunt, crawled again tonight; the pick may come back.")
        lines.append('')
        for e in expired:
            lines.append(f"#{e['flag_id']} {e['company']}: {e['title']}"
                         + (f" ({e['release_date']})" if e['release_date'] else ''))
            lines.append(f"  {_file(e['url'])} was held {e['days_held']} days"
                         + (f" (approved, sent back on {e['bounced_on']})" if e.get('bounced_on') else '')
                         + f": {e['url']}")
            lines.append('')
    if stats:
        lines.append('')
        lines.append('Hunt: ' + ', '.join(f'{k} {stats[k]}' for k in (
            'flags_hunted', 'auto_queued', 'jev_queued', 'awaiting_approval', 'approved_queued',
            'approved_bounced', 'expired_holds', 'skipped_changed', 'jev_asked',
            'awaiting_review', 'not_found', 'exhausted') if k in stats))
    text = '\n'.join(lines)
    html = ('<pre style="font-family: Menlo, Consolas, monospace; font-size: 13px; '
            f'white-space: pre-wrap;">{escape(text)}</pre>')
    return subject, text, html
