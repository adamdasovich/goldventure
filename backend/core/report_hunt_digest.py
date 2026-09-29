"""
Morning digest of the flags the nightly report hunt auto-queued.

Since c06 (commit c75eb92) the hunt can queue Jev's pick when no candidate
passes the regex gates. The morning audit (c17) only reverts an ingestion that
reads as the wrong kind of document; a genuine report tied to the wrong event
passes it. Before this digest the only traces of a Jev auto-queue were the
flag's review_notes, the jev_* keys in its candidates and the [HUNT] log lines
(c06 review, 2026-09-28). This lists every flag the hunt queued that night,
regex and Jev alike, so a person can cancel a wrong one before the GPU runs it.

hunt_technical_reports_task builds one entry per auto-queued flag with
entry(); notifications.send_report_hunt_digest formats and sends them. No
entries, no email.
"""
from datetime import date
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from django.conf import settings
from django.utils.html import escape


def entry(flag, company, target, candidate: Dict, job, job_created: bool, job_variant: bool,
          decision=None) -> Dict:
    """What the digest says about one auto-queued flag. Plain values only."""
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
        'job_id': job.id,
        'job_created': bool(job_created),
        'job_status': job.status,
        # The job was found under a cache-buster variant of the URL
        # (report_hunter.find_variant_job), not created or matched exactly.
        'job_url': job.url if job_variant else '',
        'by_jev': pick is not None,
        'confidence': round(pick.confidence, 2) if pick is not None else None,
        'rank': (pick.index + 1) if pick is not None and pick.index is not None else None,
        'options': pick.options if pick is not None else None,
        'gates_passed': list(decision.passed) if pick is not None else [],
    }


def _file(url: str) -> str:
    try:
        return unquote(urlparse(url).path.rsplit('/', 1)[-1]) or url
    except Exception:  # noqa: BLE001 - a display name, never worth failing on
        return url


def _job_line(e: Dict) -> str:
    if e['job_created']:
        return f"Job {e['job_id']}: new, pending for the GPU."
    where = (f" It is stored under the cache-buster URL {e['job_url']}." if e['job_url'] else '')
    return (f"Job {e['job_id']}: already on file ({e['job_status']}); the flag closed on it "
            f"with no GPU run.{where}")


def format_digest(entries: List[Dict], stats: Optional[Dict] = None,
                  day: Optional[date] = None) -> Tuple[str, str, str]:
    """(subject, plain text, html) for the night's auto-queues."""
    day = day or date.today()
    site = getattr(settings, 'SITE_URL', 'https://juniorminingintelligence.com').rstrip('/')
    by_jev = sum(1 for e in entries if e['by_jev'])
    subject = (f"Report hunt {day:%Y-%m-%d}: {len(entries)} auto-queued"
               + (f", {by_jev} on Jev's pick" if by_jev else ''))

    lines = [subject, '']
    for e in entries:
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
        lines.append(f"  {_job_line(e)}")
        lines.append('')

    lines.append(f"To reject a document before the GPU runs it, cancel its job at {site}/admin/document-queue; "
                 f"the flag goes back to review with its candidates. Flags: {site}/admin/news-flags-reports")
    if stats:
        lines.append('')
        lines.append('Hunt: ' + ', '.join(f'{k} {stats[k]}' for k in (
            'flags_hunted', 'auto_queued', 'jev_queued', 'jev_asked', 'awaiting_review',
            'not_found', 'exhausted') if k in stats))
    text = '\n'.join(lines)
    html = ('<pre style="font-family: Menlo, Consolas, monospace; font-size: 13px; '
            f'white-space: pre-wrap;">{escape(text)}</pre>')
    return subject, text, html
