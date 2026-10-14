"""Weekly Socrates quality report (core/socrates_quality.py): Monday 7:30 AM
ET on the default queue, mailed to the superusers and written to the log."""

from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(queue='default', soft_time_limit=300, time_limit=360)
def socrates_quality_report_task(days: int = 7, send: bool = True) -> dict:
    from core.notifications import _deliver
    from core.socrates_quality import quality_stats, render_report, report_recipients

    stats = quality_stats(days=days)
    text = render_report(stats)
    logger.info('[SOCRATES QUALITY]\n%s', text)
    sent = []
    if send:
        subject = (f"Ask Socrates: {stats['answers']} answers, {stats['negative_answers']} negative, "
                   f"{stats['avg_duration_ms'] / 1000:.0f} s average")
        html = '<pre style="font: 13px/1.4 monospace">' + text.replace('<', '&lt;') + '</pre>'
        for email in report_recipients():
            try:
                _deliver(subject, text, html, email)
                sent.append(email)
            except Exception:  # noqa: BLE001
                logger.exception('[SOCRATES QUALITY] could not mail %s', email)
    return {'answers': stats['answers'], 'negative': stats['negative_answers'], 'sent': sent}
