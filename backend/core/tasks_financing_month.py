"""The monthly financing report's freeze (core/financing_month.py,
2026-12-09): on the month's first trading day the month before is counted
and stored, the page goes live at /reports/financings/<YYYY-MM>, and
ADMIN_EMAIL gets the figures, the checks to read and the trade-press note
as a draft (EmailService.send_admin_notice; the note is the owner's to
send: nothing here sends it outside)."""

import json
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


def notice_text(report) -> str:
    from core import financing_month as fm

    figures = report.data
    year, month = report.month.year, report.month.month
    note = fm.press_note(figures, fm.page_url(year, month))
    checks = report.checks or {}
    lines = [
        f"The monthly financing report for {figures['label']} is live:",
        fm.page_url(year, month),
        '',
        *fm.summary_lines(figures),
        '',
        'To read before it is quoted:',
        f"- rounds with a closing date in the month that are not marked closed: "
        f"{checks.get('not_closed_with_a_closing_date_in_month') or 'none'}",
        f"- equity rounds with no release behind them: {checks.get('no_release') or 'none'}",
        f"- companies with no metal assigned: {', '.join(checks.get('metal_not_assigned') or []) or 'none'}",
        f"- rounds on file twice, counted once: {checks.get('counted_twice_removed', 0)}",
        '',
        'A round recorded or corrected after today is not in the page. To count the month again:',
        f"  manage.py financing_month_report --month {fm.month_key(year, month)} --apply --force",
        '',
        'The note for the trade press, as a draft (yours to send):',
        '',
        f"Subject: {note['subject']}",
        note['body'],
    ]
    return '\n'.join(lines)


@shared_task(name='core.tasks_financing_month.monthly_financing_report_task')
def monthly_financing_report_task(send: bool = True):
    from core import financing_month as fm
    from core.trading_calendar import today_et

    today = today_et()
    due = fm.month_due(today)
    if not due:
        return {'due': None}
    year, month = due
    report, created = fm.store(year, month, today=today)
    logger.info('[FINANCING MONTH] %s %s: %s', fm.month_key(year, month),
                'stored' if created else 'already on file',
                json.dumps({k: report.data[k] for k in ('equity', 'other') if k in report.data})[:400])
    if not created:
        return {'due': fm.month_key(year, month), 'created': False}
    try:
        from core import frontend_cache
        frontend_cache.revalidate(['/reports/financings', f'/reports/financings/{fm.month_key(year, month)}'])
    except Exception:  # the hub refreshes within its hour anyway
        logger.exception('[FINANCING MONTH] revalidation failed')
    if send:
        try:
            from core.email_service import EmailService
            EmailService.send_admin_notice(f"Monthly financing report: {report.data['label']}",
                                           notice_text(report))
        except Exception:
            logger.exception('[FINANCING MONTH] notice failed')
    return {'due': fm.month_key(year, month), 'created': True}
