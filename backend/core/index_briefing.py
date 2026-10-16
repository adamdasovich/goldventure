"""
The JMI indexes as the briefings show them: one row per published index
with its level and its moves, and a company's week against its own index.

Read by the daily briefing (core/views/dashboard.py: the dashboard card,
the Monday email and the headline facts) and the weekly snapshot's intro
flag. The arithmetic is core/index_calc.py's; nothing here writes.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from .index_calc import benchmark, index_summary, level_on_or_before, today_et
from .models import IndexDefinition
from .models.indexes import ensure_definitions

# An index is introduced as new for this long after its live_from date: the
# briefings carry a "new" tag and a one-line explainer until then.
NEW_FOR_DAYS = 30

SHORT_NAMES = {
    'jmi': 'JMI',
    'jmi-gold': 'JMI Gold',
    'jmi-silver': 'JMI Silver',
    'jmi-copper': 'JMI Copper',
    'jmi-lithium': 'JMI Lithium',
}


def _pct(a, b) -> Optional[float]:
    if a is None or b is None or not b:
        return None
    return round(float(Decimal(a) / Decimal(b) - Decimal(1)) * 100.0, 2)


def is_new(index: IndexDefinition, on: Optional[date] = None) -> bool:
    """True while the index went live within NEW_FOR_DAYS of `on`."""
    if index.live_from is None:
        return False
    on = on or today_et()
    return on >= index.live_from and (on - index.live_from).days <= NEW_FOR_DAYS


def index_strip(window_days: int = 7, today: Optional[date] = None) -> list[dict]:
    """The published indexes with a level today: level, day change, change
    over `window_days` (the briefing's window), change since the base, and
    whether the index is still new. An index with no open spells (too small
    since its last review) is left out: its latest level is not today's."""
    today = today or today_et()
    out = []
    for idx in ensure_definitions():
        if not idx.is_published:
            continue
        s = index_summary(idx)
        latest = s['latest']
        if latest is None or not s['active']:
            continue
        week = level_on_or_before(idx, latest.date - timedelta(days=window_days))
        prev = level_on_or_before(idx, latest.date - timedelta(days=1))
        out.append({
            'code': idx.code,
            'name': idx.name,
            'short_name': SHORT_NAMES.get(idx.code, idx.name),
            'date': latest.date.isoformat(),
            'level': round(float(latest.level), 2),
            'day_change_pct': _pct(latest.level, prev.level if prev else None),
            'week_change_pct': _pct(latest.level, week.level if week and week.date >= idx.base_date else None),
            'since_base_pct': _pct(latest.level, idx.base_value),
            'members': s['members'],
            'small_sample': s['small_sample'],
            'status': latest.status,
            'is_new': is_new(idx, today),
        })
    return out


def company_vs_index(company, window_days: int = 7) -> Optional[dict]:
    """The company's price change against its own index over the window:
    {code, name, from, company_pct, index_pct}. None when the company is in
    no index or either side has no close at the window's start."""
    b = benchmark(company, windows=((window_days, 'window'),))
    if not b:
        return None
    win = next((w for w in b['windows'] if w['label'] == 'window'), None)
    if win is None:
        return None
    return {
        'code': b['index_code'],
        'name': b['index_name'],
        'short_name': SHORT_NAMES.get(b['index_code'], b['index_name']),
        'from': win['from'],
        'company_pct': round(win['company'] * 100.0, 2),
        'index_pct': round(win['index'] * 100.0, 2),
        'small_sample': b.get('small_sample', False),
    }
