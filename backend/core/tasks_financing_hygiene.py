"""
Nightly financing hygiene (2026-10-14).

The audit found 642 flags marked false positive, many of them updates to a
round already on file, 21 flags confirmed as a financing with no record
behind them, and rounds whose history (announce, upsize, close) was never
linked. The assistant's financing answers inherit all of that. This task
runs the owner's own repair tools every night and sends what it cannot
settle to the review queue:

  1. supersede_recorded_flags --apply   early-step flags of rounds already
                                        closed are linked and marked reviewed
  2. backfill_closing_flags --apply     the closing release of a queued
                                        announcement is flagged (a Claude read
                                        per candidate, cents, under the
                                        extraction daily cap)
  3. confirmed flags with no record     back to 'pending' with a note, so the
                                        queue shows them
  4. rounds with a gap                  closed rounds with no close amendment
                                        or no source flag are counted and
                                        listed in the log and the weekly
                                        quality report

Runs at 11:30 PM ET on the default queue, after the day's scrape, flags
and extractions have settled.
"""

from __future__ import annotations

import io
import logging
from typing import Dict, List

from celery import shared_task
from django.core.management import call_command
from django.utils import timezone

logger = logging.getLogger(__name__)


def reopen_recordless_confirmed_flags(apply: bool = True) -> List[int]:
    """Flags marked 'reviewed_financing' that produced no financing, no
    amendment and no closing: the reviewer's click never became a record."""
    from core.models import NewsReleaseFlag
    qs = (NewsReleaseFlag.objects
          .filter(status='reviewed_financing', created_financing__isnull=True)
          .filter(amendments__isnull=True, closed_financings__isnull=True)
          .select_related('news_release'))
    ids = list(qs.values_list('id', flat=True))
    if apply and ids:
        for flag in qs:
            flag.status = 'pending'
            flag.review_notes = (f'Reopened {timezone.now().date().isoformat()}: confirmed as a financing but no '
                                 f'record was created. Was: {flag.review_notes}')[:2000]
            flag.save(update_fields=['status', 'review_notes'])
    return ids


def rounds_with_gaps() -> Dict[str, List[int]]:
    """Closed rounds whose history is incomplete."""
    from core.models import Financing
    closed = Financing.objects.filter(is_deleted=False, is_closed=True)
    no_close = list(closed.exclude(amendments__kind='close').values_list('id', flat=True))
    no_source = list(closed.filter(source_news_flag__isnull=True).values_list('id', flat=True))
    return {'no_close_amendment': no_close, 'no_source_flag': no_source}


@shared_task(queue='default', soft_time_limit=1500, time_limit=1800)
def financing_hygiene_task(closing_limit: int = 25) -> Dict:
    out: Dict = {'ran_at': timezone.now().isoformat()}
    for name, args in (('supersede_recorded_flags', ['--apply']),
                       ('backfill_closing_flags', ['--apply', '--limit', str(closing_limit)])):
        buf = io.StringIO()
        try:
            call_command(name, *args, stdout=buf, stderr=buf)
            out[name] = buf.getvalue()[-1500:]
        except Exception as exc:  # noqa: BLE001
            logger.exception('[FIN HYGIENE] %s failed', name)
            out[name] = f'failed: {exc}'
    reopened = reopen_recordless_confirmed_flags(apply=True)
    out['reopened_flags'] = reopened
    gaps = rounds_with_gaps()
    out['rounds_with_gaps'] = {k: len(v) for k, v in gaps.items()}
    logger.info('[FIN HYGIENE] reopened %d record-less confirmed flags; rounds with gaps: %s',
                len(reopened), out['rounds_with_gaps'])
    return out
