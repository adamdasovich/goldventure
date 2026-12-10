"""Weekly read of the links on the site's own pages (core/link_check.py,
2026-12-09): Sundays 6:05 AM ET on the default queue. Mails ADMIN_EMAIL only
when a link is broken or a page did not open; a clean run is one log line.
`LINK_CHECK_WEEKLY=0` in `.env` stops it."""

import logging
import os

from celery import shared_task
from django.conf import settings

logger = logging.getLogger(__name__)

# The full read is about 150 pages and under a thousand links, one request
# at a time: minutes. The limit only keeps a hung site from holding a slot.
MAX_SECONDS = 20 * 60


@shared_task(name='core.tasks_link_check.check_page_links_task', soft_time_limit=1500, time_limit=1800)
def check_page_links_task(send: bool = True):
    if os.getenv('LINK_CHECK_WEEKLY', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        logger.info('[LINK CHECK] switched off (LINK_CHECK_WEEKLY)')
        return {'skipped': 'switched off'}
    from core import link_check

    report = link_check.run(settings.SITE_URL, max_seconds=MAX_SECONDS)
    lines = report.lines(redirects=False)
    logger.info('[LINK CHECK] %s', lines[0])
    for line in lines[1:]:
        logger.warning('[LINK CHECK] %s', line.strip())
    mailed = False
    if send and not report.ok:
        try:
            from core.email_service import EmailService
            text = '\n'.join(
                ['The weekly read of the links on the site\'s own pages found these:', ''] + lines + [
                    '',
                    'A BROKEN line is a link on a page of ours that does not answer 200; the page named is the',
                    'first that carries it. Fix the link in the page\'s source (or restore the address), deploy,',
                    'then: manage.py check_page_links <the page>',
                    'An ANCHOR line is a link to #something that no element of the target page carries as its',
                    'id: the link opens the page at its top. A LOCAL line is a link to an address only the',
                    'server can open (localhost, a private address): it is broken for every reader.',
                ])
            subject = (f'Link check: {len(report.broken)} broken link(s), {len(report.pages_failed)} page(s) '
                       f'not opening')
            if report.missing_anchors:
                subject += f', {len(report.missing_anchors)} missing anchor(s)'
            if report.local:
                subject += f', {len(report.local)} link(s) to a local address'
            mailed = bool(EmailService.send_admin_notice(subject, text))
        except Exception:  # noqa: BLE001 - the log lines above still say what was found
            logger.exception('[LINK CHECK] notice not sent')
    return {
        'pages_read': report.pages_read, 'links_asked': report.links_asked,
        'broken': len(report.broken), 'pages_failed': len(report.pages_failed),
        'redirects': len(report.redirects), 'missing_anchors': len(report.missing_anchors),
        'local': len(report.local), 'seconds': round(report.seconds),
        'stopped_early': report.stopped_early, 'mailed': mailed,
    }
