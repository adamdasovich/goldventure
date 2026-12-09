"""Weekly read of each company's US trading symbol from its stored releases
(core/us_listing.py, 2026-12-09): keeps Company.us_symbol / us_market, which
the profile shows beside the home listing, in step with new OTC listings,
tier moves and renames."""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='core.tasks_us_listing.refresh_us_symbols_task')
def refresh_us_symbols_task():
    from core.us_listing import refresh

    report = refresh(apply=True)
    logger.info('[US SYMBOLS] read %d, found %d, set %d, changed %d, cleared %d, editor-held %d',
                report['read'], report['found'], len(report['set']), len(report['changed']),
                len(report['cleared']), report['kept_admin'])
    for row in report['changed'] + report['cleared']:
        logger.info('[US SYMBOLS] %s', row)
    if report['set'] or report['changed'] or report['cleared']:
        # A profile's header and description name the symbol: drop the
        # cached pages of the companies it moved for.
        try:
            from core import frontend_cache
            ids = [row[0] for row in report['set'] + report['changed'] + report['cleared']]
            logger.info('[US SYMBOLS] %s', frontend_cache.summary(frontend_cache.revalidate_companies(ids)))
        except Exception:  # the pages refresh within their hour anyway
            logger.exception('[US SYMBOLS] revalidation failed')
    return {k: (len(v) if isinstance(v, list) else v) for k, v in report.items()}
