"""
The data exports' abuse alerts (core/data_exports/limits.py), sent from the
default queue so a refused or finished export never waits on SendGrid.
"""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(ignore_result=True, time_limit=120, soft_time_limit=100)
def send_export_alert_task(rule, who, log_id):
    from core.data_exports.limits import deliver
    from core.models import ExportLog

    log = ExportLog.objects.select_related('user').filter(pk=log_id).first()
    if log is None:
        logger.warning('Export alert %s for %s: log %s is gone', rule, who, log_id)
        return
    deliver(rule, who, log)
