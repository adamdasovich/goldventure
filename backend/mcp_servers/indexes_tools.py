"""
Assistant tools over the JMI market indexes (core/index_calc.py).

  indexes_levels              the five indexes: latest level, changes,
                              members; one index's recent history on request
  indexes_constituents        members of one index with weights, largest first
  indexes_company_benchmark   one company's return against its index

Handlers return plain dicts (floats, ISO dates). Registered in
mcp_servers/tool_registry.py under the `indexes_` prefix.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Dict

from core.trading_calendar import today_et

from .base import BaseMCPServer

CODES = ('jmi', 'jmi-gold', 'jmi-silver', 'jmi-copper', 'jmi-lithium')


def _f(v):
    return float(v) if v is not None else None


def _pct(ratio):
    """index_calc's ratio (-0.187) as a percentage (-18.72), the form
    core/index_briefing.py gives the briefings. Handed as the ratio under a
    name with no unit, the month's change was printed as "-0.19%" for -18.7%
    on all five indexes (2026-11-27)."""
    return None if ratio is None else round(ratio * 100.0, 2)


class IndexesToolsServer(BaseMCPServer):
    """JMI index tools."""

    def __init__(self, company_id: int = None, user=None):
        super().__init__(company_id, user)

    def _register_tools(self):
        self.register_tool(
            'indexes_levels',
            "The JMI Junior Mining Index and its gold, silver, copper and lithium sub-indexes: latest "
            "level (1,000 on 2026-03-02), day, 7-day, one-month and since-base changes in percent "
            "(month_change_pct -18.72 is a fall of 18.72%), member counts, and "
            "the last N trading days of one index when `code` is given. Use for 'how is the junior "
            "sector doing', 'how are gold juniors doing this month', 'what is the JMI at'.",
            {
                'type': 'object',
                'properties': {
                    'code': {'type': 'string', 'description': "Optional: one of jmi, jmi-gold, jmi-silver, jmi-copper, jmi-lithium for its history"},
                    'days': {'type': 'integer', 'description': 'History length in days when code is given (default 30, max 400)'},
                },
            },
            self._levels,
        )
        self.register_tool(
            'indexes_constituents',
            "Members of one JMI index with current weights, prices, day moves and market caps, largest "
            "weight first, and its recent changes (adds and drops at each quarterly review, deletions "
            "between reviews, restatements). Use for 'who is in the copper index', 'largest weights in "
            "the JMI', 'is X in the gold index', 'who was added at the last review'.",
            {
                'type': 'object',
                'properties': {
                    'code': {'type': 'string', 'description': "One of jmi, jmi-gold, jmi-silver, jmi-copper, jmi-lithium (default jmi)"},
                    'limit': {'type': 'integer', 'description': 'Members to return (default 25, max 300)'},
                    'company': {'type': 'string', 'description': 'Optional: a company name or ticker to look up in the index'},
                },
            },
            self._constituents,
        )
        self.register_tool(
            'indexes_company_benchmark',
            "One company's price return beside its JMI index (its commodity sub-index, else the master) "
            "over 1, 3 and 6 months and since the base date, in percent (company_pct -45.8 is a fall "
            "of 45.8%). Use for 'how has X done against its peers', "
            "'is X outperforming the gold juniors'.",
            {
                'type': 'object',
                'properties': {
                    'company': {'type': 'string', 'description': 'Company name, ticker or numeric id'},
                },
                'required': ['company'],
            },
            self._benchmark,
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _resolve_with_candidates(ref: str):
        """(company, candidate names): one resolution, the ambiguity kept."""
        from .rag_utils import resolve_company
        ref = (ref or '').strip()
        if not ref:
            return None, []
        if ref.isdigit():
            from core.models import Company
            return Company.objects.filter(id=int(ref), is_deleted=False).first(), []
        return resolve_company(ref)

    @staticmethod
    def _index(code: str):
        from core.models import IndexDefinition
        code = (code or 'jmi').strip().lower()
        if code in ('gold', 'silver', 'copper', 'lithium'):
            code = f'jmi-{code}'
        return IndexDefinition.objects.filter(code=code, is_published=True).first()

    @staticmethod
    def _change_over(idx, latest, days: int):
        """The latest level against the level `days` earlier (the last one on
        or before that day, never one before the base date), as a
        percentage; None when the index has no such level. The briefing
        strip's own reading (index_briefing.index_strip)."""
        from core.index_calc import level_on_or_before
        earlier = level_on_or_before(idx, latest.date - timedelta(days=days))
        if earlier is None or earlier.date < idx.base_date or not earlier.level:
            return None
        return _pct(float(Decimal(latest.level) / Decimal(earlier.level) - 1))

    @staticmethod
    def _summary(idx) -> Dict:
        from core.index_calc import index_summary
        s = index_summary(idx)
        out = {'code': idx.code, 'name': idx.name, 'commodity': idx.commodity or 'all',
               'base': f'{idx.base_value} on {idx.base_date.isoformat()}', 'url': f'/indexes/{idx.code}'}
        latest = s['latest']
        if latest is None:
            out['status'] = 'not yet calculated'
            return out
        out.update({
            'date': latest.date.isoformat(), 'level': _f(latest.level),
            'status': latest.status if s['active'] else 'not calculated (too few members since this date)',
            'day_change_pct': _pct(s['day_change']),
            # The site's standard window. Without it, asked how the indexes
            # had moved in the past 7 days, an answer of 2026-11-27 gave the
            # day and the month and said no 7-day figure exists.
            'change_7d_pct': IndexesToolsServer._change_over(idx, latest, 7),
            'month_change_pct': _pct(s['month_change']),
            'since_base_pct': _pct(s['since_base']), 'members': s['members'],
            'weighting': 'equal (small sample)' if s['small_sample'] else 'market cap, capped',
            'reconstructed': s['reconstructed'],
        })
        return out

    # ------------------------------------------------------------------ handlers
    def _levels(self, code: str = None, days: int = 30) -> Dict:
        from core.models import IndexDefinition, IndexValue
        from core.models.indexes import ensure_definitions
        defs = [d for d in ensure_definitions() if d.is_published]
        out = {'as_of': None, 'indexes': [self._summary(d) for d in defs],
               'note': 'Price indexes in Canadian dollars, calculated after each TSX close from the '
                       "platform's own price feed; levels before the live date are reconstructed. "
                       'The _pct figures are percentages: day against the session before, change_7d_pct '
                       'and month against the level 7 and 30 days earlier, since the base. '
                       'Methodology: /indexes/methodology'}
        dates = [i.get('date') for i in out['indexes'] if i.get('date')]
        out['as_of'] = max(dates) if dates else None
        if code:
            idx = self._index(code)
            if idx is None:
                out['error'] = f'No index {code}; codes are {", ".join(CODES)}'
                return out
            days = max(5, min(int(days or 30), 400))
            since = today_et() - timedelta(days=days)
            out['history'] = {
                'code': idx.code,
                'values': [{'date': d.isoformat(), 'level': _f(lv), 'status': st}
                           for d, lv, st in IndexValue.objects.filter(index=idx, date__gte=since)
                           .order_by('date').values_list('date', 'level', 'status')],
            }
        return out

    def _constituents(self, code: str = 'jmi', limit: int = 25, company: str = None) -> Dict:
        from core.index_calc import constituents_on
        from core.models import IndexValue
        idx = self._index(code)
        if idx is None:
            return {'error': f'No index {code}; codes are {", ".join(CODES)}'}
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        as_of = latest.date if latest else today_et()
        members = []
        for i, m in enumerate(constituents_on(idx, as_of)['rows'], 1):
            c, r = m['company'], m['row']
            members.append({
                'rank': i, 'company_id': c.id, 'name': c.name, 'ticker': c.ticker_symbol,
                'exchange': c.exchange, 'url': c.profile_path, 'commodity': r.commodity,
                'weight_pct': float(m['weight'] * 100), 'price': float(m['price']),
                'day_change_pct': _f(m['change_percent']), 'market_cap': float(m['market_cap']),
                'member_since': r.effective_from.isoformat(),
            })
        out = {'code': idx.code, 'name': idx.name, 'as_of': as_of.isoformat(), 'members_total': len(members),
               'url': f'/indexes/{idx.code}'}
        if company:
            c, names = self._resolve_with_candidates(company)
            if c is None:
                out['lookup'] = {'company': company, 'found': False, 'in_index': None, 'member': None,
                                 'note': (f'"{company}" matches several companies: {", ".join(names)}'
                                          if names else f'No company matches "{company}"')}
            else:
                hit = next((m for m in members if m['company_id'] == c.id), None)
                out['lookup'] = {'company': c.name, 'found': True, 'in_index': hit is not None, 'member': hit}
        limit = max(1, min(int(limit or 25), 300))
        out['members'] = members[:limit]
        out['recent_changes'] = self._recent_changes(idx)
        return out

    @staticmethod
    def _recent_changes(idx, n: int = 8):
        """The index's latest public events (adds and drops at a review, a
        deletion between reviews, a restatement), as the index page lists
        them (core/views/indexes.py index_events). The full member list a
        review event carries is left out: the members are in the result."""
        from core.models import IndexEvent
        from core.views.indexes import PUBLIC_EVENT_KINDS, _public_detail
        events = (IndexEvent.objects.filter(index=idx, kind__in=PUBLIC_EVENT_KINDS)
                  .exclude(kind='base').order_by('-date', '-id')[:n])
        return [{'date': e.date.isoformat(), 'kind': e.get_kind_display(),
                 'detail': {k: v for k, v in _public_detail(e).items() if k != 'members'}}
                for e in events]

    def _benchmark(self, company: str) -> Dict:
        from core.index_calc import benchmark
        c = self._resolve_company(company)
        if not c:
            return {'found': False, 'error': f'No company matches "{company}"'}
        b = benchmark(c)
        if b is None:
            return {'found': True, 'company': c.name, 'in_index': False,
                    'note': 'Not a member of any JMI index (outside the universe, size band, or price floor).'}
        # index_calc's ratios as percentages under names that say so, as
        # indexes_levels gives its changes (the company page's own endpoint
        # reads benchmark() itself and keeps the ratios).
        windows = [{'label': w['label'], 'from': w['from'],
                    'company_pct': _pct(w['company']), 'index_pct': _pct(w['index'])}
                   for w in b['windows']]
        return {'found': True, 'company': c.name, 'ticker': c.ticker_symbol, 'url': c.profile_path,
                'in_index': True, **{**b, 'windows': windows}, 'index_url': f"/indexes/{b['index_code']}"}
