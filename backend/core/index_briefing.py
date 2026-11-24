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

from .index_calc import _ratio, company_index, index_summary, level_on_or_before, today_et
from .models import IndexDefinition
from .models.indexes import ensure_definitions

# An index is introduced as new for this long after its live_from date: the
# briefings carry a "new" tag and a one-line explainer until then.
NEW_FOR_DAYS = 30


def _pct(ratio: Optional[float]) -> Optional[float]:
    """index_calc's ratio (0.0125) as the percent the briefings print (1.25)."""
    return None if ratio is None else round(ratio * 100.0, 2)


def short_name(index: IndexDefinition) -> str:
    """'JMI' for the master; a sub-index's own name is already short."""
    return 'JMI' if index.is_master else index.name


def base_label(index: IndexDefinition) -> str:
    """'1,000 on March 2, 2026': the one sentence every surface uses for
    the base, read from the row so a rebased index is described right."""
    d = index.base_date
    return f"{index.base_value:,.0f} on {d.strftime('%B')} {d.day}, {d.year}"


def is_new(index: IndexDefinition, on: Optional[date] = None) -> bool:
    """True while the index went live within NEW_FOR_DAYS of `on`."""
    if index.live_from is None:
        return False
    on = on or today_et()
    return on >= index.live_from and (on - index.live_from).days <= NEW_FOR_DAYS


def index_strip(window_days: int = 7, today: Optional[date] = None, defs=None) -> list[dict]:
    """The published indexes with a level today: level, day change, change
    over `window_days` (the briefing's window), change since the base, and
    whether the index is still new. An index with no open spells (too small
    since its last review) is left out: its latest level is not today's."""
    today = today or today_et()
    out = []
    for idx in defs or ensure_definitions():
        if not idx.is_published:
            continue
        s = index_summary(idx)
        latest = s['latest']
        if latest is None or not s['active']:
            continue
        week = level_on_or_before(idx, latest.date - timedelta(days=window_days))
        if week is not None and week.date < idx.base_date:
            week = None
        out.append({
            'code': idx.code,
            'name': idx.name,
            'short_name': short_name(idx),
            'base_label': base_label(idx),
            'date': latest.date.isoformat(),
            'level': round(float(latest.level), 2),
            'day_change_pct': _pct(s['day_change']),
            'week_change_pct': _pct(_ratio(latest.level, week.level if week else None)),
            'since_base_pct': _pct(s['since_base']),
            'members': s['members'],
            'small_sample': s['small_sample'],
            'status': latest.status,
            'is_new': is_new(idx, today),
        })
    return out


def company_vs_index(company, first_close, last_close, defs=None, strip=None,
                     start_date: Optional[date] = None, end_date: Optional[date] = None) -> Optional[dict]:
    """The company's move between two of its closes against its own index
    over the same dates: {code, name, short_name, from, to, company_pct,
    index_pct, small_sample}. `first_close` / `last_close` are the
    StockPrice rows the card's own change is read from, so the two numbers
    on a card agree. `strip` (index_strip's rows, by code) supplies the
    small-sample flag; None when the company is in no index, or the index
    has no level on or before either date.

    `start_date` / `end_date` are the span's own days when the closes were
    carried into it (briefing_prices.read_window: a company that did not
    trade on the span's first or last day is priced at its close before
    it). The index is then read on those days, as the strip reads it, not
    on the older days the closes happen to carry."""
    if not first_close or not last_close or not first_close.close_price:
        return None
    idx = company_index(company.id, defs or ensure_definitions())
    if idx is None:
        return None
    start = level_on_or_before(idx, start_date or first_close.date)
    end = level_on_or_before(idx, end_date or last_close.date)
    if start is None or end is None or start.date < idx.base_date or end.date <= start.date:
        return None
    row = (strip or {}).get(idx.code) or {}
    return {
        'code': idx.code,
        'name': idx.name,
        'short_name': short_name(idx),
        'from': start.date.isoformat(),
        'to': end.date.isoformat(),
        'company_pct': _pct(_ratio(Decimal(last_close.close_price), Decimal(first_close.close_price))),
        'index_pct': _pct(_ratio(end.level, start.level)),
        'small_sample': bool(row.get('small_sample', False)),
    }
