"""
Assistant tools over insider activity (SEDI filings via TMX Money).

  insiders_company_summary   one company: buys vs sells over 30/90/365 days,
                             placement take-up, the latest filings
  insiders_recent_buying     across the platform: net buyers and sellers
                             over a window, optionally one exchange
  insiders_search_insider    one person across every company they filed at

Handlers return plain dicts (floats, ISO dates). Registered in
mcp_servers/tool_registry.py under the `insiders_` prefix.
"""

from typing import Dict

from django.db.models import Count, Q

from core.insider_signals import to_float as _f

from .base import BaseMCPServer


def _iso(d):
    return d.isoformat() if d else None


class InsidersToolsServer(BaseMCPServer):
    """Insider-activity tools."""

    def __init__(self, company_id: int = None, user=None):
        super().__init__(company_id, user)

    # ------------------------------------------------------------------ registry
    def _register_tools(self):
        self.register_tool(
            'insiders_company_summary',
            "Insider trading at one company from SEDI filings: open-market buys vs sells over 30, "
            "90 and 365 days (Canadian dollars), insiders taking up placements, and the latest "
            "filings. Use for 'are insiders buying X', 'who sold at X', 'insider activity at X'.",
            {
                'type': 'object',
                'properties': {
                    'company': {'type': 'string', 'description': 'Company name, ticker or numeric id'},
                    'limit': {'type': 'integer', 'description': 'Latest filings to return (default 10, max 50)'},
                },
                'required': ['company'],
            },
            self._company_summary,
        )
        self.register_tool(
            'insiders_recent_buying',
            "Which companies' insiders are net buyers or net sellers on the open market over a "
            "window (default 30 days), biggest first, with cluster buys (two or more insiders "
            "buying within ten days). Use for 'where are insiders buying', 'insider buying this month'.",
            {
                'type': 'object',
                'properties': {
                    'days': {'type': 'integer', 'description': 'Window in days (7-365, default 30)'},
                    'exchange': {'type': 'string', 'description': "Optional: 'tsx', 'tsxv' or 'cse'"},
                    'limit': {'type': 'integer', 'description': 'Companies per side (default 10, max 50)'},
                },
            },
            self._recent_buying,
        )
        self.register_tool(
            'insiders_search_insider',
            "Find one insider by name and list their filings across every company they are an "
            "insider of. Use for 'what has <person> bought', 'which companies is <person> an insider of'.",
            {
                'type': 'object',
                'properties': {
                    'name': {'type': 'string', 'description': "Part of the insider's name as filed (surname first on SEDI)"},
                    'limit': {'type': 'integer', 'description': 'Filings to return (default 20, max 100)'},
                },
                'required': ['name'],
            },
            self._search_insider,
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _filing(f) -> Dict:
        return {
            'date': _iso(f.transaction_date), 'filed': _iso(f.filing_date),
            'insider': f.insider_name, 'relationship': f.relationship,
            'transaction': f.transaction_type, 'category': f.category,
            'security': f.security_designation, 'units': _f(f.amount),
            'unit_price': _f(f.unit_price), 'currency': f.price_currency or 'CAD',
            'value': _f(f.market_value), 'is_buy': f.amount > 0,
            'balance_after': _f(f.balance_after),
        }

    @staticmethod
    def _window(w: Dict) -> Dict:
        return {
            'buys': {k: _f(v) for k, v in w['buys'].items()},
            'sells': {k: _f(v) for k, v in w['sells'].items()},
            'net_units': _f(w['net_units']), 'net_value': _f(w['net_value']),
            'placements': {k: _f(v) for k, v in w['placements'].items()},
        }

    # ------------------------------------------------------------------ handlers
    def _company_summary(self, company: str, limit: int = 10) -> Dict:
        from core.models import InsiderCoverageState, InsiderFiling
        from core.tasks_insiders import company_insider_summary
        c = self._resolve_company(company)
        if not c:
            return {'found': False, 'error': f'No company matches "{company}"'}
        limit = max(1, min(int(limit or 10), 50))
        summary = company_insider_summary(c.id)
        coverage = InsiderCoverageState.objects.filter(company=c).first()
        latest = list(InsiderFiling.objects.filter(company=c)
                      .order_by('-transaction_date', '-tmx_transaction_id')[:limit])
        return {
            'found': True,
            'company': {'id': c.id, 'name': c.name, 'ticker': c.ticker_symbol, 'exchange': c.exchange,
                        'url': f'/companies/{c.id}-{c.slug}?tab=insiders' if c.slug else f'/companies/{c.id}?tab=insiders'},
            'coverage': coverage.status if coverage else 'pending',
            'coverage_note': (coverage.last_result if coverage and coverage.status != 'covered' else ''),
            'filings_on_record': summary['filings_count'],
            'latest_transaction_date': _iso(summary['latest_transaction_date']),
            'currency_note': 'Dollar totals are Canadian dollars; filings in other currencies are counted in foreign_count only.',
            'windows': {k: self._window(v) for k, v in summary['windows'].items()},
            'conviction': summary.get('conviction'),
            'cluster': summary.get('cluster'),
            'latest_filings': [self._filing(f) for f in latest],
            'source': 'SEDI filings as published by TMX Money; official record at sedi.ca',
        }

    def _recent_buying(self, days: int = 30, exchange: str = '', limit: int = 10) -> Dict:
        from core.insider_signals import cluster_buys
        from core.tasks_insiders import recent_insider_activity
        days = max(7, min(int(days or 30), 365))
        limit = max(1, min(int(limit or 10), 50))
        exchange = (exchange or '').strip().lower()
        board = recent_insider_activity(days=days, limit=limit, exchange=exchange)

        def row(r):
            return {
                'company_id': r['company_id'], 'company': r['company_name'], 'ticker': r['ticker_symbol'],
                'exchange': r['exchange'], 'buy_count': r['buy_count'], 'sell_count': r['sell_count'],
                'buy_value': _f(r['buy_value']), 'sell_value': _f(r['sell_value']),
                'net_value': _f(r['net_value']), 'insiders': r['insiders'],
                'last_trade': _iso(r['last_transaction_date']),
                'url': f"/companies/{r['company_id']}-{r['company_slug']}?tab=insiders",
            }

        clusters = [c for c in cluster_buys(since_days=days) if not exchange or c['exchange'] == exchange]
        return {
            'days': days, 'exchange': exchange or 'all',
            'net_buyers': [row(r) for r in board['buyers']],
            'net_sellers': [row(r) for r in board['sellers']],
            'cluster_buys': [{
                'company_id': c['company_id'], 'company': c['company_name'], 'ticker': c['ticker_symbol'],
                'exchange': c['exchange'], 'insiders': c['insiders'], 'filings': c['filings'],
                'value': _f(c['value']), 'first_date': _iso(c['first_date']), 'last_date': _iso(c['last_date']),
                'names': c['names'],
            } for c in clusters[:limit]],
            'definition': 'Open-market trades of equity shares only; grants, exercises, plan purchases and buybacks are excluded. Canadian dollars.',
            'board_url': '/insiders',
        }

    def _search_insider(self, name: str, limit: int = 20) -> Dict:
        from core.models import InsiderFiling
        from .people_tools import name_q, name_tokens
        name = (name or '').strip()
        if len(name) < 3:
            return {'found': False, 'error': 'Give at least three characters of the name'}
        limit = max(1, min(int(limit or 20), 100))
        # Word by word in any order: SEDI files "Harquail, David", the reader
        # types "David Harquail", and the substring match this used to be
        # found nothing (2026-10-14). A single token still matches a surname.
        tokens = name_tokens(name)
        if not tokens:
            return {'found': False, 'error': 'Give at least three characters of the name'}
        qs = InsiderFiling.objects.filter(name_q('insider_name', tokens)).select_related('company')
        people = (qs.order_by().values('insider_number', 'insider_name')
                  .annotate(filings=Count('id'), companies=Count('company_id', distinct=True))
                  .order_by('-filings')[:10])
        if not people:
            return {
                'found': False,
                'error': f'No SEDI insider filings match "{name}". That is only the insider '
                         'filings: run people_search_person for the management table, the '
                         'news releases naming them and their financings before saying the '
                         'platform has no record of this person.',
            }
        filings = list(qs.order_by('-transaction_date', '-tmx_transaction_id')[:limit])
        by_company = (qs.order_by().values('company_id', 'company__name', 'company__ticker_symbol', 'company__slug')
                      .annotate(filings=Count('id'),
                                buys=Count('id', filter=Q(category='open_market', amount__gt=0)),
                                sells=Count('id', filter=Q(category='open_market', amount__lt=0)))
                      .order_by('-filings'))
        return {
            'found': True,
            'matches': [{'insider_number': p['insider_number'], 'name': p['insider_name'],
                         'filings': p['filings'], 'companies': p['companies']} for p in people],
            'companies': [{'company_id': r['company_id'], 'company': r['company__name'],
                           'ticker': r['company__ticker_symbol'], 'filings': r['filings'],
                           'open_market_buys': r['buys'], 'open_market_sells': r['sells'],
                           'url': f"/companies/{r['company_id']}-{r['company__slug']}?tab=insiders"}
                          for r in by_company[:25]],
            'filings': [{**self._filing(f), 'company': f.company.name, 'ticker': f.company.ticker_symbol}
                        for f in filings],
        }
