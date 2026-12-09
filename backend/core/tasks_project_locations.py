"""Weekly check of the projects' stored provinces (core/project_locations.py,
2026-12-09): keeps Project.location_verified, which page titles read, in
step with new projects and edited provinces."""

import logging
from collections import Counter

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='core.tasks_project_locations.verify_project_locations_task')
def verify_project_locations_task():
    from core.project_locations import verify

    rows = verify(apply=True)
    tally = Counter(r['verdict'] for r in rows)
    logger.info('[PROJECT LOCATIONS] %d projects: %s', len(rows), dict(tally))
    return dict(tally)
