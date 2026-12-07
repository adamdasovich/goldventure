"""
Why the GPU queue is not moving, for the admin page's Queue tab.

The orchestrator (gpu_orchestrator.py, its own root process) creates a droplet
when the queue is due. When DigitalOcean answers 422 for every configured
size ("Size is not available in this region") it asks again at its next poll,
a minute later, and until 2026-12-07 it said so only in its log: six reports
queued at 07:31 that morning sat "Pending" on the page with nothing to say
why, while the log held one refusal a minute from 07:51.

Each refusal is now kept in the orchestrator's state file, three fields
beside the droplet's own, and the web process reads them from there:

    next_refusal()   the orchestrator, on a poll that every size refused
    no_capacity()    the page: the refusals still going on, or None

The instants are timezone-aware (UTC); the state file's older fields are
naive local times and are not read here.
"""
import json
from datetime import datetime, timedelta, timezone

STATE_FILE = '/var/run/gpu_orchestrator_state.json'

# Refusals further apart than this are two outages, not one: the queue was
# emptied or its batch day ended in between, and the orchestrator stopped
# asking. It polls every 60 s.
OUTAGE_GAP = timedelta(minutes=10)

# A last refusal older than this is not "now": nothing is due any more, a
# droplet came up some other way, or the orchestrator is not running. The
# page then says nothing rather than repeat an old refusal.
FRESH = timedelta(minutes=5)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_instant(value):
    """An aware datetime from the state file's ISO string, or None."""
    if not value or not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def next_refusal(since, last, attempts, now):
    """
    (since, last, attempts) after a poll on which every size was refused.
    The first refusal, or one more than OUTAGE_GAP after the last, starts a
    new count.
    """
    if since is None or last is None or now - last > OUTAGE_GAP:
        return now, now, 1
    return since, now, int(attempts or 0) + 1


def no_capacity(now=None, path=None):
    """
    {'since', 'last_attempt', 'attempts'} while DigitalOcean is refusing
    every GPU size, else None: no state file (a dev machine), no refusal on
    record, a droplet on the books, or a last refusal older than FRESH.
    Never raises: the page's list of jobs must not depend on this file.
    """
    try:
        with open(path or STATE_FILE, encoding='utf-8') as fh:
            state = json.load(fh)
        if not isinstance(state, dict) or state.get('droplet_id'):
            return None
        since = parse_instant(state.get('no_capacity_since'))
        last = parse_instant(state.get('no_capacity_last'))
        if since is None or last is None:
            return None
        now = now or utc_now()
        if now - last > FRESH:
            return None
        return {
            'since': since.isoformat(),
            'last_attempt': last.isoformat(),
            'attempts': int(state.get('no_capacity_attempts') or 0),
        }
    except Exception:  # noqa: BLE001 - a missing, unreadable or half-written file
        return None
