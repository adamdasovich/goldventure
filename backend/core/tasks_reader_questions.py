"""What readers ask Socrates, on a schedule (2026-12-07). All on the default
queue: none of it loads the embedding stack.

- notify_company_request_task: the one mail about a new name a tool could
  not resolve, queued by the answer that missed it (core/company_requests.py).
- notify_request_watchers_task: the note to readers who asked to be told
  when a company is added, queued when its request is settled.
- reader_cases_task, 3:20 AM ET daily: settles requests whose company is on
  file now, then labels the day's reader questions and files them under
  needs (core/reader_needs.py; billed, about a cent a question).
- reader_proposals_task, Monday 6:45 AM ET: this week's proposals, ahead of
  the 7:30 quality mail that carries them.

READER_NEEDS_AUTO=0 in .env stops the two billed runs; the mails and the
page go on.
"""

from __future__ import annotations

import logging
import os

from celery import shared_task

logger = logging.getLogger(__name__)


def _auto() -> bool:
    return os.getenv('READER_NEEDS_AUTO', '1').strip().lower() not in ('0', 'false', 'no', 'off')


@shared_task(queue='default', soft_time_limit=120, time_limit=150, ignore_result=True)
def notify_company_request_task(request_id: int) -> bool:
    from core.company_requests import notify
    return notify(request_id)


@shared_task(queue='default', soft_time_limit=300, time_limit=330, ignore_result=True)
def notify_request_watchers_task(request_id: int) -> dict:
    from core.company_requests import notify_watchers
    return notify_watchers(request_id)


@shared_task(queue='default', soft_time_limit=1500, time_limit=1560)
def reader_cases_task(limit: int = 200) -> dict:
    from core import company_requests, reader_needs
    out = {}
    try:
        # Settles only: the hints import rag_utils, which this worker's
        # memory cap does not fit; the Gaps tab computes them as it loads.
        out['requests'] = company_requests.refresh_open(hints=False)
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY REQUEST] nightly refresh failed')
    if not _auto():
        logger.info('[READER NEEDS] READER_NEEDS_AUTO is off: no cases labelled')
        return out
    out['cases'] = reader_needs.run_cases(limit=limit, apply=True)
    return out


@shared_task(queue='default', soft_time_limit=600, time_limit=660)
def reader_proposals_task() -> dict:
    from core import reader_needs
    if not _auto():
        logger.info('[READER NEEDS] READER_NEEDS_AUTO is off: no proposals made')
        return {}
    return reader_needs.run_weekly(apply=True)
