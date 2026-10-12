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

from .base import BaseMCPServer

CODES = ('jmi', 'jmi-gold', 'jmi-silver', 'jmi-copper', 'jmi-lithium')


def _f(v):
    return float(v) if v is not None else None


def _pct(a, b):
    if a is None or b is None or not b:
        return None
    return float(Decimal(a) / Decimal(b) - 1)


class IndexesToolsServer(BaseMCPServer):
    """JMI index tools."""

    def __init__(self, company_id: int = None, user=None):
        super().__init__(company_id, user)

    def _register_tools(self):
        self.register_tool(
            'indexes_levels',
            "The JMI Junior Mining Index and its gold, silver, copper and lithium sub-indexes: latest "
            "level (1,000 on 2026-03-02), day, one-month and since-base changes, member counts, and "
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
            "weight first. Use for 'who is in the copper index', 'largest weights in the JMI', "
            "'is X in the gold index'.",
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
            "over 1, 3 and 6 months and since the base date. Use for 'how has X done against its peers', "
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
    def _resolve_company(ref: str):
        from core.models import Company
        ref = (ref or '').strip()
        if not ref:
            return None
        qs = Company.objects.filter(is_deleted=False)
        if ref.isdigit():
            return qs.filter(id=int(ref)).first()
        by_ticker = qs.filter(ticker_symbol__iexact=ref).first()
        if by_ticker:
            return by_ticker
        return (qs.filter(Company.name_q(ref)).order_by('name').first()
                or qs.filter(name__icontains=ref).order_by('name').first())

    @staticmethod
    def _index(code: str):
        from core.models import IndexDefinition
        code = (code or 'jmi').strip().lower()
        if code in ('gold', 'silver', 'copper', 'lithium'):
            code = f'jmi-{code}'
        return IndexDefinition.objects.filter(code=code).first()

    @staticmethod
    def _summary(idx) -> Dict:
        from core.index_calc import basket_on, level_on_or_before
        from core.models import IndexValue
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        out = {'code': idx.code, 'name': idx.name, 'commodity': idx.commodity or 'all',
               'base': f'{idx.base_value} on {idx.base_date.isoformat()}', 'url': f'/indexes/{idx.code}'}
        if latest is None:
            out['status'] = 'not yet calculated'
            return out
        prev = IndexValue.objects.filter(index=idx, date__lt=latest.date).order_by('-date').first()
        month = level_on_or_before(idx, latest.date - timedelta(days=30))
        members = basket_on(idx, latest.date).count()
        out.update({
            'date': latest.date.isoformat(), 'level': _f(latest.level), 'status': latest.status,
            'day_change': _pct(latest.level, prev.level if prev else None),
            'month_change': _pct(latest.level, month.level if month else None),
            'since_base': _pct(latest.level, idx.base_value),
            'members': members,
            'weighting': 'equal (small sample)' if (not idx.is_master and members < idx.equal_weight_below) else 'market cap, capped',
            'reconstructed': idx.live_from is None or latest.date < idx.live_from,
        })
        return out

    # ------------------------------------------------------------------ handlers
    def _levels(self, code: str = None, days: int = 30) -> Dict:
        from core.models import IndexDefinition, IndexValue
        from core.models.indexes import ensure_definitions
        defs = ensure_definitions()
        out = {'as_of': None, 'indexes': [self._summary(d) for d in defs],
               'note': 'Price indexes in Canadian dollars, calculated after each TSX close from the '
                       "platform's own price feed; levels before the live date are reconstructed. "
                       'Methodology: /indexes/methodology'}
        dates = [i.get('date') for i in out['indexes'] if i.get('date')]
        out['as_of'] = max(dates) if dates else None
        if code:
            idx = self._index(code)
            if idx is None:
                out['error'] = f'No index {code}; codes are {", ".join(CODES)}'
                return out
            days = max(5, min(int(days or 30), 400))
            since = date.today() - timedelta(days=days)
            out['history'] = {
                'code': idx.code,
                'values': [{'date': d.isoformat(), 'level': _f(lv), 'status': st}
                           for d, lv, st in IndexValue.objects.filter(index=idx, date__gte=since)
                           .order_by('date').values_list('date', 'level', 'status')],
            }
        return out

    def _constituents(self, code: str = 'jmi', limit: int = 25, company: str = None) -> Dict:
        from core.index_calc import basket_on, closes_as_of
        from core.models import IndexValue, StockPrice
        idx = self._index(code)
        if idx is None:
            return {'error': f'No index {code}; codes are {", ".join(CODES)}'}
        latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
        as_of = latest.date if latest else date.today()
        rows = list(basket_on(idx, as_of))
        ids = [r.company_id for r in rows]
        closes = closes_as_of(ids, as_of)
        changes = dict(StockPrice.objects.filter(company_id__in=ids, date=as_of)
                       .values_list('company_id', 'change_percent'))
        items = []
        total = Decimal(0)
        for r in rows:
            p = closes.get(r.company_id, (None,))[0]
            if p is None:
                continue
            mv = Decimal(p) * r.shares * Decimal(r.cap_factor)
            total += mv
            items.append((r, Decimal(p), mv))
        members = []
        for r, p, mv in items:
            c = r.company
            members.append({
                'company_id': c.id, 'name': c.name, 'ticker': c.ticker_symbol, 'exchange': c.exchange,
                'url': c.profile_path, 'commodity': r.commodity,
                'weight_pct': float(mv / total * 100) if total else 0.0, 'price': float(p),
                'day_change_pct': _f(changes.get(r.company_id)), 'market_cap': float(p * r.shares),
                'member_since': r.effective_from.isoformat(),
            })
        members.sort(key=lambda m: m['weight_pct'], reverse=True)
        for i, m in enumerate(members, 1):
            m['rank'] = i
        out = {'code': idx.code, 'name': idx.name, 'as_of': as_of.isoformat(), 'members_total': len(members),
               'url': f'/indexes/{idx.code}'}
        if company:
            c = self._resolve_company(company)
            hit = next((m for m in members if c and m['company_id'] == c.id), None)
            out['lookup'] = {'company': c.name if c else company, 'in_index': hit is not None, 'member': hit}
        limit = max(1, min(int(limit or 25), 300))
        out['members'] = members[:limit]
        return out

    def _benchmark(self, company: str) -> Dict:
        from core.index_calc import benchmark
        c = self._resolve_company(company)
        if not c:
            return {'found': False, 'error': f'No company matches "{company}"'}
        b = benchmark(c)
        if b is None:
            return {'found': True, 'company': c.name, 'in_index': False,
                    'note': 'Not a member of any JMI index (outside the universe, size band, or price floor).'}
        return {'found': True, 'company': c.name, 'ticker': c.ticker_symbol, 'url': c.profile_path,
                'in_index': True, **b, 'index_url': f"/indexes/{b['index_code']}"}
