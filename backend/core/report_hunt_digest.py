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

hunt_technical_reports_task builds one entry per flag with entry();
notifications.send_report_hunt_digest formats and sends them. No entries, no
email.
"""
from datetime import date
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from django.conf import settings
from django.utils.html import escape


def entry(flag, company, target, candidate: Dict, job, job_created: bool, job_variant: bool,
          decision=None, awaiting: bool = False) -> Dict:
    """
    What the digest says about one flag. Plain values only.

    awaiting: a Jev pick held for approval; job is then the job that already
    holds the document, or None when approving would create one.
    """
    pick = decision.pick if decision is not None else None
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
        'by_jev': pick is not None,
        'confidence': round(pick.confidence, 2) if pick is not None else None,
        'rank': (pick.index + 1) if pick is not None and pick.index is not None else None,
        'options': pick.options if pick is not None else None,
        'gates_passed': list(decision.passed) if pick is not None else [],
        'awaiting': bool(awaiting),
    }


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
        lines.append(f"  JEV PICK: confidence {e['confidence']:.2f}, candidate {e['rank']} "
                     f"of {e['options']}; no candidate passed the regex gates.")
        lines.append('  Gates passed: ' + '; '.join(e['gates_passed']))
    else:
        lines.append(f"  Regex pick, score {e['score']}: " + '; '.join(e['score_reasons']))


def format_digest(entries: List[Dict], stats: Optional[Dict] = None,
                  day: Optional[date] = None) -> Tuple[str, str, str]:
    """(subject, plain text, html) for the night's held picks and auto-queues."""
    day = day or date.today()
    site = getattr(settings, 'SITE_URL', 'https://juniorminingintelligence.com').rstrip('/')
    queue_page = f'{site}/admin/document-queue'
    awaiting = [e for e in entries if e.get('awaiting')]
    queued = [e for e in entries if not e.get('awaiting')]
    by_jev = sum(1 for e in queued if e['by_jev'])
    parts = []
    if awaiting:
        parts.append(f'{len(awaiting)} awaiting your approval')
    if queued:
        parts.append(f"{len(queued)} auto-queued" + (f", {by_jev} on Jev's pick" if by_jev else ''))
    subject = f"Report hunt {day:%Y-%m-%d}: " + ', '.join(parts or ['nothing queued'])

    lines = [subject, '']
    if awaiting:
        lines.append(f"AWAITING YOUR APPROVAL ({len(awaiting)}): Jev picked these when no candidate "
                     f"passed the regex gates. Nothing is queued until you approve it.")
        lines.append('')
        for e in awaiting:
            _describe(lines, e)
            lines.append(f"  {_awaiting_job_line(e)}")
            lines.append(f"  Approve or reject: {queue_page}")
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
                     f"Flags: {site}/admin/news-flags-reports")
    if stats:
        lines.append('')
        lines.append('Hunt: ' + ', '.join(f'{k} {stats[k]}' for k in (
            'flags_hunted', 'auto_queued', 'jev_queued', 'awaiting_approval', 'jev_asked',
            'awaiting_review', 'not_found', 'exhausted') if k in stats))
    text = '\n'.join(lines)
    html = ('<pre style="font-family: Menlo, Consolas, monospace; font-size: 13px; '
            f'white-space: pre-wrap;">{escape(text)}</pre>')
    return subject, text, html
