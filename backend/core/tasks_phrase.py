"""Phrase of the Week: the Friday draft (core/phrase_of_the_week.py).

Fridays at 6:00 AM Toronto the week's draft is made (or re-run, if the
editor made one already) and the editor is told it waits. Nothing here
publishes: the editor reads it on /admin/phrase-of-the-week and presses
Publish before the Snapshot goes out at 5:30 PM.
"""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


def _notice_text(entry, week) -> str:
    from . import phrase_of_the_week as pw
    admin = f'{pw.SITE}/admin/phrase-of-the-week?week={week.isoformat()}'
    if entry is None:
        return (f'No practice of the catalogue qualifies for the week ending {week:%B} {week.day} '
                f'(at least {pw.MIN_ROWS} rows from {pw.MIN_COMPANIES} companies in the past 7 days, and '
                f'{pw.MIN_RECORD_ROWS} rows behind the record figure). Nothing goes out with the Snapshot '
                f'unless you make one: {admin}')
    if entry.status == 'published':
        return f'The week ending {week:%B} {week.day} is already published: {admin}'
    rendered = pw.render(entry.practice, entry.figures or {}, entry.example)
    checks = '\n'.join(f"- {'ok' if g['ok'] else 'NOT OK'}: {g['label']}" for g in pw.guards(entry))
    return (f"{rendered['title']}\n\n{pw.plain_text(rendered)}\n\nChecks:\n{checks}\n\n"
            f'Read it, edit the fictional example if you like, and press Publish before the Snapshot goes '
            f'out at 5:30 PM. The figures run again when you publish. {admin}')


@shared_task(bind=True, time_limit=600, soft_time_limit=540)
def draft_phrase_of_the_week_task(self):
    from . import phrase_of_the_week as pw
    from .email_service import EmailService
    from .trading_calendar import today_et

    week = pw.friday_on_or_after(today_et())
    entry = pw.make_draft(week)
    logger.info('[PHRASE] draft for %s: %s', week,
                f'{entry.practice} ({entry.status})' if entry is not None else 'none qualifies')
    subject = (f'Phrase of the Week: a draft for {week:%B} {week.day} waits'
               if entry is not None and entry.status == 'draft'
               else f'Phrase of the Week: nothing drafted for {week:%B} {week.day}')
    # To the Monday quality mail's recipients: ADMIN_EMAIL was the settings
    # default (admin@example.com) on the server until 2026-12-05, when it was set.
    from .socrates_quality import report_recipients
    text = _notice_text(entry, week)
    for to in report_recipients():
        try:
            EmailService._send_html(to, f'[JMI] {subject}', None, text, 'phrase of the week draft')
        except Exception as e:  # noqa: BLE001
            logger.warning('[PHRASE] the editor notice failed: %s', e)
    return {'week': week.isoformat(), 'practice': getattr(entry, 'practice', None),
            'status': getattr(entry, 'status', None)}
