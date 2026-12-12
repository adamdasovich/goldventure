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

`revalidate_companies(ids)` is what a path that deletes, re-dates or
retitles releases calls once its write has committed (2026-11-29): the
release admin, the held-item Allow action, the release repair commands,
and any one-off repair script after its --apply.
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
    profile's A/B arm B route (frontend lib/experiments.ts, prof1: cached
    under its own path, which the proxy rewrites to), the commodity archives
    and /news."""
    cid = int(company.id)
    slug = (getattr(company, 'slug', '') or '').strip()
    out = [f'/companies/{cid}', f'/companies/{cid}/news']
    if slug:
        out[:0] = [f'/companies/{cid}-{slug}', f'/companies/{cid}-{slug}/news',
                   f'/companies/{cid}-{slug}/ab-b']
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


def revalidate_companies(companies) -> Dict:
    """Drop the cached pages of these companies (rows or ids) in one call:
    each one's profile and news archive, the commodity archives and /news.
    Never raises; {'ok', 'companies', 'paths', 'instances', 'calls', 'error'}."""
    try:
        from core.models import Company
        ids, rows = set(), {}
        for c in companies or ():
            if c is None:
                continue
            if hasattr(c, 'pk'):
                rows[int(c.pk)] = c
            else:
                ids.add(int(c))
        ids -= set(rows)
        if ids:
            rows.update({c.id: c for c in Company.objects.filter(id__in=ids).only('id', 'slug')})
        paths = list(dict.fromkeys(p for c in rows.values() for p in company_paths(c)))
    except Exception as exc:  # noqa: BLE001 - a data fix must not fail on the cache
        logger.warning('[FRONTEND CACHE] could not build the paths: %s', exc)
        return {'ok': False, 'companies': 0, 'paths': 0, 'instances': [], 'calls': 0,
                'error': f'{type(exc).__name__}: {exc}'[:200]}
    if not paths:
        return {'ok': True, 'companies': 0, 'paths': 0, 'instances': [], 'calls': 0, 'error': ''}
    out = revalidate(paths)
    return {**out, 'companies': len(rows), 'paths': len(paths)}


def summary(result: Dict) -> str:
    """One line for a command's output or an admin message."""
    if result.get('ok'):
        if not result.get('paths'):
            return 'Cached pages: nothing to drop.'
        return (f"Cached pages dropped for {result.get('companies', 0)} company(ies) on "
                f"{len(result.get('instances') or [])} instance(s).")
    return ("Cached pages NOT confirmed dropped"
            + (f" ({result['error']})" if result.get('error') else '')
            + ": they may show the old rows for up to an hour, or run "
              "manage.py revalidate_pages --company ID.")
