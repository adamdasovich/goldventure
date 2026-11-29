"""Drop the frontend's cached renders after a data fix (2026-11-28).

A company's profile and news archive are ISR pages of an hour, the
commodity archives of half an hour, and each of the two pm2 instances keeps
its own copy; `revalidatePath` reaches only the instance that ran it. On
2026-11-27 twelve deleted BULGOLD posts stayed on three pages for over 40
minutes after the rows were gone.

`revalidate(paths)` posts the paths to the frontend's loopback-only route
(frontend/app/internal/revalidate/route.ts) on a new connection each time
until every instance has answered (the cluster hands connections out in
turn), at most ATTEMPTS calls. It never raises: a data fix must not fail
because the frontend is down; the result says what happened.

Needs REVALIDATE_SECRET, the same value in backend/.env and the frontend's
environment. `manage.py revalidate_pages --company ID` is the command.
"""

import json
import logging
import os
import urllib.error
import urllib.request
from typing import Dict, Iterable, List

logger = logging.getLogger(__name__)

FRONTEND_URL = os.environ.get('FRONTEND_INTERNAL_URL', 'http://127.0.0.1:3000')
INSTANCES = int(os.environ.get('FRONTEND_INSTANCES', '2') or 2)   # ecosystem.config.js `instances`
ATTEMPTS = 8
TIMEOUT_S = 10


def company_paths(company) -> List[str]:
    """The cached pages a change to one company's releases or data reaches:
    its profile and news archive (canonical and bare-id addresses), the
    commodity archives and /news."""
    cid = int(company.id)
    slug = (getattr(company, 'slug', '') or '').strip()
    out = [f'/companies/{cid}', f'/companies/{cid}/news']
    if slug:
        out[:0] = [f'/companies/{cid}-{slug}', f'/companies/{cid}-{slug}/news']
    return out + ['/news/[commodity]', '/news']


def _post(paths: List[str], secret: str) -> Dict:
    req = urllib.request.Request(
        f'{FRONTEND_URL}/internal/revalidate', method='POST',
        data=json.dumps({'paths': paths}).encode(),
        headers={'Content-Type': 'application/json', 'X-Revalidate-Secret': secret, 'Connection': 'close'})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        return json.loads(resp.read() or b'{}')


def revalidate(paths: Iterable[str]) -> Dict:
    """{'ok', 'instances', 'calls', 'error'}: ok when INSTANCES distinct
    instances confirmed the paths."""
    paths = [p for p in paths if isinstance(p, str) and p.startswith('/')]
    secret = os.environ.get('REVALIDATE_SECRET', '')
    if not secret:
        return {'ok': False, 'instances': [], 'calls': 0, 'error': 'REVALIDATE_SECRET is not set'}
    seen, calls, error = set(), 0, ''
    while len(seen) < INSTANCES and calls < ATTEMPTS:
        calls += 1
        try:
            answer = _post(paths, secret)
        except (urllib.error.URLError, OSError, ValueError) as e:
            error = f'{type(e).__name__}: {e}'[:200]
            continue
        seen.add(str(answer.get('instance') if answer.get('instance') is not None else answer.get('pid')))
    ok = len(seen) >= INSTANCES
    if not ok:
        logger.warning('[FRONTEND CACHE] %d of %d instances confirmed after %d calls %s',
                       len(seen), INSTANCES, calls, error)
    return {'ok': ok, 'instances': sorted(seen), 'calls': calls, 'error': error}
