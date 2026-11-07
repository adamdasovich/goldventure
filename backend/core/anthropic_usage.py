"""
Anthropic's own bill, read with the Admin API (2026-11-07), to check the
Socrates ledger (core/socrates_costs.py) against what is actually charged.

Endpoint: GET /v1/organizations/analytics/cost, the Usage and Cost
Analytics API (beta header analytics-usage-cost-2026-08-24), which
Anthropic recommends over the legacy /cost_report for new integrations.
Docs: platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api.
Raw HTTP on purpose: the pinned SDK (anthropic 0.75.0) has no
client.beta.organization.

- Needs an Admin API credential in ANTHROPIC_ADMIN_API_KEY in the server
  .env: an Admin API key (sk-ant-admin01-...), or a personal or service
  account key that is not scoped to a workspace (the Console's new
  navigation, 2026-11, has no Admin keys page; such a key acts as the
  admin it is linked to). Either is an organisation-admin credential: it is
  only ever sent to api.anthropic.com, and never logged.
- Amounts are decimal strings in cents with six decimals ("41280.000000"
  is $412.80). Data refreshes within about 4 hours, up to 24; only complete
  UTC days before ``data_refreshed_at`` are compared.
- claude-sonnet-5 is Socrates' model and nothing else on the platform uses
  it (2026-11-07), so that model's rows, tokens plus web_search, are
  Socrates' bill. Keep it that way, or give Socrates its own API key and
  filter on api_key_id instead.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

COST_URL = 'https://api.anthropic.com/v1/organizations/analytics/cost'
API_VERSION = '2026-10-21'
BETA = 'analytics-usage-cost-2026-08-24'
USER_AGENT = 'GoldVenture/1.0 (https://juniorminingintelligence.com)'
CACHE_KEY = 'anthropic:analytics-cost:v1:{end}'
CACHE_TTL = 3600
WINDOW_DAYS = 30           # a request may span at most 31 days
EARLIEST = datetime(2026, 1, 1, tzinfo=dt_timezone.utc)  # the API's floor
MAX_PAGES = 20
TIMEOUT = 20


class AnthropicUsageError(Exception):
    pass


def admin_key() -> str:
    return (getattr(settings, 'ANTHROPIC_ADMIN_API_KEY', '') or '').strip()


def _iso(dt: datetime) -> str:
    return dt.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def fetch_cost_rows(start: datetime, end: datetime) -> Tuple[List[Dict], Optional[str]]:
    """Every row of the cost report for [start, end), one per UTC day, model
    and cost type, following next_page. Returns (rows, data_refreshed_at)."""
    key = admin_key()
    if not key:
        raise AnthropicUsageError('ANTHROPIC_ADMIN_API_KEY is not set in the server .env')
    headers = {'x-api-key': key, 'anthropic-version': API_VERSION, 'anthropic-beta': BETA,
               'user-agent': USER_AGENT}
    base = [('starting_at', _iso(start)), ('ending_at', _iso(end)), ('time_bucket_width', '1d'),
            ('group_by[]', 'model'), ('group_by[]', 'cost_type')]
    rows: List[Dict] = []
    refreshed = None
    page = None
    for _ in range(MAX_PAGES):
        params = base + ([('page', page)] if page else [])
        try:
            resp = requests.get(COST_URL, params=params, headers=headers, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise AnthropicUsageError(f'could not reach the Admin API: {exc.__class__.__name__}') from exc
        if resp.status_code != 200:
            try:
                detail = (resp.json().get('error') or {}).get('message') or ''
            except ValueError:
                detail = ''
            raise AnthropicUsageError(f'HTTP {resp.status_code} from the Admin API'
                                      + (f': {detail[:200]}' if detail else ''))
        body = resp.json()
        rows.extend(body.get('data') or [])
        refreshed = body.get('data_refreshed_at') or refreshed
        if not body.get('has_more') or not body.get('next_page'):
            break
        page = body['next_page']
    return rows, refreshed


def _usd(row: Dict) -> Decimal:
    amount = ((row.get('cost') or {}).get('amount')) or '0'
    try:
        return Decimal(str(amount)) / 100
    except Exception:  # noqa: BLE001
        return Decimal(0)


def anthropic_costs(model: str, now: Optional[datetime] = None, refresh: bool = False) -> Dict[str, Any]:
    """The last WINDOW_DAYS complete UTC days of the bill: the whole account
    by day and by model, and `model`'s share (tokens and web search).
    Cached an hour; the API asks for no more than one call a minute."""
    if not admin_key():
        return {'available': False, 'reason': 'ANTHROPIC_ADMIN_API_KEY is not set in the server .env'}
    now = (now or datetime.now(dt_timezone.utc)).astimezone(dt_timezone.utc)
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = max(end - timedelta(days=WINDOW_DAYS), EARLIEST)
    cache_key = CACHE_KEY.format(end=end.date().isoformat())
    if not refresh:
        hit = cache.get(cache_key)
        if hit is not None:
            return hit
    try:
        rows, refreshed = fetch_cost_rows(start, end)
    except AnthropicUsageError as exc:
        logger.warning('[ANTHROPIC USAGE] %s', exc)
        return {'available': False, 'error': str(exc)}

    days: Dict[str, Dict[str, Decimal]] = {}
    by_model: Dict[str, Decimal] = {}
    for row in rows:
        d = (row.get('starting_at') or '')[:10]
        group = row.get('group') or {}
        usd = _usd(row)
        bucket = days.setdefault(d, {'org': Decimal(0), 'model': Decimal(0), 'model_web_search': Decimal(0)})
        bucket['org'] += usd
        name = group.get('model') or '(no model)'
        by_model[name] = by_model.get(name, Decimal(0)) + usd
        if group.get('model') == model:
            bucket['model'] += usd
            if group.get('cost_type') == 'web_search':
                bucket['model_web_search'] += usd
    month_start = end.replace(day=1) if end.day > 1 else (end - timedelta(days=1)).replace(day=1)
    result = {
        'available': True,
        'model': model,
        'data_refreshed_at': refreshed,
        'start': start.date().isoformat(), 'end': end.date().isoformat(),
        'org_30d': float(sum((b['org'] for b in days.values()), Decimal(0))),
        'org_month': float(sum((b['org'] for d, b in days.items() if d >= month_start.date().isoformat()),
                               Decimal(0))),
        'org_month_label': month_start.strftime('%B %Y'),
        'by_model': sorted(({'model': k, 'cost': round(float(v), 4)} for k, v in by_model.items()),
                           key=lambda r: -r['cost']),
        'days': [{'date': d, 'org': round(float(b['org']), 4), 'model': round(float(b['model']), 4),
                  'model_web_search': round(float(b['model_web_search']), 4)}
                 for d, b in sorted(days.items())],
    }
    cache.set(cache_key, result, CACHE_TTL)
    return result


def reconcile(now: Optional[datetime] = None, refresh: bool = False) -> Dict[str, Any]:
    """Anthropic's charge for Socrates' model against the ledger, day by
    UTC day, over the complete days both cover (after the ledger's first,
    partial day, at most the last 7, before data_refreshed_at)."""
    from django.db.models import Min, Sum
    from django.db.models.functions import TruncDate

    from claude_integration.client_optimized import ASSISTANT_MODEL
    from core.models import SocratesSpend

    costs = anthropic_costs(ASSISTANT_MODEL, now=now, refresh=refresh)
    if not costs.get('available'):
        return costs
    first = SocratesSpend.objects.aggregate(first=Min('created_at'))['first']
    refreshed = costs.get('data_refreshed_at')
    try:
        fresh_until = (datetime.fromisoformat(refreshed.replace('Z', '+00:00')).date()
                       if refreshed else None)
    except ValueError:
        fresh_until = None
    ledger = {
        r['d'].isoformat(): r['cost'] for r in
        SocratesSpend.objects.annotate(d=TruncDate('created_at', tzinfo=dt_timezone.utc))
        .values('d').annotate(cost=Sum('cost_usd')).order_by('d')
    }
    first_day = first.astimezone(dt_timezone.utc).date().isoformat() if first else None
    compared = []
    for day in costs['days']:
        d = day['date']
        # The ledger's first day is partial (it started mid-day): skip it.
        if first_day is None or d <= first_day:
            continue
        # A day counts once Anthropic's data covers all of it.
        if fresh_until is not None and d >= fresh_until.isoformat():
            continue
        compared.append({'date': d, 'anthropic': day['model'], 'anthropic_web_search': day['model_web_search'],
                         'ledger': round(float(ledger.get(d) or 0), 4)})
    compared = compared[-7:]
    a = sum(c['anthropic'] for c in compared)
    b = sum(c['ledger'] for c in compared)
    return {
        **costs,
        'compared': compared,
        'compared_days': len(compared),
        'anthropic_socrates': round(a, 4),
        'ledger_socrates': round(b, 4),
        'difference_pct': round(100 * (b - a) / a, 1) if a else None,
    }
