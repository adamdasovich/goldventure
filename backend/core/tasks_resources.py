"""Resource and economic-study figures from technical reports, a few a night (2026-12-06).

`ResourceEstimate` and `EconomicStudy` rows were written only by the hand-run
`extract_resources`; nothing ran it after a report was processed, so 362 of 479
reports had never been read for them (every lithium and uranium junior returned
"no resource estimates on record" from `insights_resource_growth`). This runs it
on the reports it has not read, newest first, `RESOURCE_EXTRACT_NIGHTLY` a night
(12 by default: about US$0.20 a report on claude-opus-5, so a night is a couple of
dollars and the backlog clears in about a month without a spike on the Anthropic
spend limit). A report read is marked (`Document.resources_extracted_at`), found
nothing or not; a failed call leaves it unmarked. `RESOURCE_EXTRACT_NIGHTLY=0`
stops it. A report processed by the GPU droplet is picked up the next night.
"""
import logging
import os

from celery import shared_task
from django.core.management import call_command

logger = logging.getLogger(__name__)

DEFAULT_PER_NIGHT = 12
NIGHTLY_MAX_COST = 6.0      # US dollars: a night's own cap, about three times what 12 reports cost


def per_night() -> int:
    try:
        return max(0, int(os.environ.get('RESOURCE_EXTRACT_NIGHTLY', DEFAULT_PER_NIGHT)))
    except ValueError:
        return DEFAULT_PER_NIGHT


@shared_task(bind=True, time_limit=1800, soft_time_limit=1740)
def extract_resources_nightly_task(self, limit=None):
    """Read up to `limit` (default `per_night()`) technical reports no one has read."""
    limit = per_night() if limit is None else int(limit)
    if limit <= 0:
        return {'skipped': 'RESOURCE_EXTRACT_NIGHTLY is 0'}
    try:
        call_command('extract_resources', unmarked=True, newest_first=True, limit=limit, max_cost=NIGHTLY_MAX_COST)
    except Exception:  # noqa: BLE001
        logger.exception('[RESOURCES] nightly extraction failed')
        return {'ok': False}
    return {'ok': True, 'limit': limit}
