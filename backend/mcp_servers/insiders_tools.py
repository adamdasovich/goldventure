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

from typing import Dict, Iterable, Optional

from django.db.models import Count, Q

from core.insider_signals import to_float as _f

from .base import BaseMCPServer


def _iso(d):
    return d.isoformat() if d else None


# --------------------------------------------------------------------------
# Tier gating (2026-10-24)
#
# The insider views are tier_gated: below Prospector the first
# FREE_PREVIEW_COUNT rows of each list survive, the rest are redacted to
# identity, and the 30-day window keeps its counts but not its dollars. The
# tools returned everything to every signed-in user and were hidden only by
# the beta override, so the model could read out what the page locks. These
# helpers apply the views' rules to a tool result; resolve_effective_tier
# carries the beta override, so a beta account still sees the figures.
# --------------------------------------------------------------------------

def _locked_windows(windows: Dict) -> Dict:
    """core/views/insiders.py's _locked_windows: 30-day counts as the
    teaser, dollars and the longer windows withheld."""
    out = {}
    for days, w in (windows or {}).items():
        if str(days) == '30' and w:
            out[days] = {
                'buys': {'count': w['buys'].get('count'), 'units': None, 'value': None,
                         'insiders': None, 'foreign_count': None},
                'sells': {'count': w['sells'].get('count'), 'units': None, 'value': None,
                          'insiders': None, 'foreign_count': None},
                'net_units': None, 'net_value': None,
                'placements': {'count': w['placements'].get('count'), 'value': None,
                               'insiders': None, 'foreign_count': None},
                'private_purchases': {'count': (w.get('private_purchases') or {}).get('count'),
                                      'value': None, 'insiders': None, 'foreign_count': None},
            }
        else:
            out[days] = None
    return out


def gate_result(result: Dict, stub: Iterable[str] = (), required: str = 'prospector') -> Dict:
    """What ``core.entitlements.tier_gated`` does to a view payload, for a
    tool result: the first FREE_PREVIEW_COUNT rows under each ``stub`` key
    stay, the rest are ``locked_row`` stubs, and the flags the frontend reads
    (is_locked, required_tier, preview_count, locked_count) are set."""
    from core.entitlements import FREE_PREVIEW_COUNT, locked_row
    gated = dict(result)
    locked_total = 0
    for key in stub:
        rows = gated.get(key)
        if not isinstance(rows, list):
            continue
        locked_total += max(0, len(rows) - FREE_PREVIEW_COUNT)
        kept = []
        for i, row in enumerate(rows):
            if i < FREE_PREVIEW_COUNT:
                kept.append(row)
                continue
            redacted = locked_row(row)
            if redacted is not None:
                kept.append(redacted)
        gated[key] = kept
    gated['is_locked'] = True
    gated['required_tier'] = required
    gated['preview_count'] = FREE_PREVIEW_COUNT
    gated['locked_count'] = locked_total
    gated['locked_note'] = ('The reader is below the Prospector tier: dollar values and rows past the '
                            'preview are withheld here as on the site. Say so if they matter to the answer.')
    return gated


class InsidersToolsServer(BaseMCPServer):
    """Insider-activity tools."""

    def __init__(self, company_id: int = None, user=None):
        super().__init__(company_id, user)
        self._entitled_cache: Optional[bool] = None

    @property
    def entitled(self) -> bool:
        """Prospector or above (beta override included), resolved once."""
        if self._entitled_cache is None:
            from core.entitlements import meets_tier
            self._entitled_cache = meets_tier(self.user, 'prospector')
        return self._entitled_cache

    # ------------------------------------------------------------------ registry
    def _register_tools(self):
        self.register_tool(
            'insiders_company_summary',
            "Insider trading at one company from SEDI filings: open-market buys vs sells over 30, "
            "90 and 365 days (Canadian dollars), insiders taking up placements (from the issuer), "
            "shares insiders bought privately from another holder (private_purchases: not a "
            "placement), and the latest filings. Use for 'are insiders buying X', 'who sold at X', 'insider activity at X'.",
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
        self.register_tool(
            'insiders_placement_takeup',
            "Which recent placements insiders put the most of their own money into, across every "
            "company, as the Insider Placement Tracker computes it: each round with the insiders' "
            "SEDI acquisitions matched to its window and price, their dollar value (Canadian dollars) "
            "and share of the round. One call ranks every round: use it for 'which placements did "
            "insiders take up most', 'biggest insider participation in financings'.",
            {
                'type': 'object',
                'properties': {
                    'days': {'type': 'integer', 'description': 'Rounds announced in the last N days (30-730, default 365)'},
                    'sort': {'type': 'string', 'enum': ['value', 'share'],
                             'description': "'value' (insider dollars, default) or 'share' (of the round)"},
                    'exchange': {'type': 'string', 'description': "Optional: 'tsx', 'tsxv' or 'cse'"},
                    'limit': {'type': 'integer', 'description': 'Rounds to return (default 15, max 50)'},
                },
            },
            self._placement_takeup,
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
            # None for a filed price that is a typo (with_price_ok), which
            # every sum leaves out too (2026-11-29).
            'value': _f(f.market_value) if getattr(f, 'price_ok', True) is not False else None,
            'is_buy': f.amount > 0,
            'balance_after': _f(f.balance_after),
        }

    @staticmethod
    def _window(w: Dict) -> Dict:
        return {
            'buys': {k: _f(v) for k, v in w['buys'].items()},
            'sells': {k: _f(v) for k, v in w['sells'].items()},
            'net_units': _f(w['net_units']), 'net_value': _f(w['net_value']),
            'placements': {k: _f(v) for k, v in w['placements'].items()},
            # Bought privately from another holder, not a placement (SEDI's
            # "carried out privately"); absent from a summary cached before.
            'private_purchases': {k: _f(v) for k, v in (w.get('private_purchases') or {}).items()},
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
        latest = list(InsiderFiling.objects.filter(company=c).with_price_ok()
                      .order_by('-transaction_date', '-tmx_transaction_id')[:limit])
        out = {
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
        if self.entitled:
            return out
        # company_insider_activity's teaser: counts, not dollars or names.
        out['windows'] = _locked_windows(out['windows'])
        if out.get('cluster'):
            out['cluster'] = {**out['cluster'], 'value': None, 'names': None}
        if out.get('conviction'):
            out['conviction'] = {k: v for k, v in out['conviction'].items()
                                 if k in ('score', 'label', 'window_days', 'as_of')}
        return gate_result(out, stub=('latest_filings',))

    def _placement_takeup(self, days: int = 365, sort: str = 'value', exchange: str = '', limit: int = 15) -> Dict:
        """The Insider Placement Tracker's rows (core/views/insider_placements.py),
        ranked here (2026-11-28: its chip took 25 tool calls and named different
        rounds on each of three asks)."""
        from datetime import timedelta

        from django.utils import timezone

        from core.insider_signals import participation_by_financing, participation_json
        from core.models import Financing
        try:
            days = max(30, min(int(days or 365), 730))
        except (TypeError, ValueError):
            days = 365
        try:
            limit = max(1, min(int(limit or 15), 50))
        except (TypeError, ValueError):
            limit = 15
        by_share = (sort or 'value') == 'share'
        exchange = (exchange or '').strip().lower()
        today = timezone.localdate()
        qs = (Financing.objects
              .filter(is_deleted=False, company__is_active=True, company__is_deleted=False,
                      announced_date__gte=today - timedelta(days=days), announced_date__lte=today)
              .select_related('company'))
        if exchange:
            qs = qs.filter(company__exchange=exchange)
        financings = list(qs)
        participation = participation_by_financing(financings)
        rows = []
        for fin in financings:
            p = participation_json(participation.get(fin.id))
            if not p:
                continue
            rows.append({
                'company_id': fin.company_id, 'company': fin.company.name, 'ticker': fin.company.ticker_symbol,
                'exchange': fin.company.exchange, 'company_slug': fin.company.slug, 'financing_id': fin.id,
                'type': fin.get_financing_type_display(), 'announced': fin.announced_date.isoformat(),
                'closed': fin.closing_date.isoformat() if fin.closing_date else None,
                'round_amount': _f(fin.amount_raised_usd), 'price_per_share': _f(fin.price_per_share),
                'insider_value_cad': p['value'], 'insiders': p['insiders'], 'filings': p['filings'],
                'share_of_round': p['share_of_round'], 'foreign_currency_filings': p['foreign_count'],
            })
        key = (lambda r: (r['share_of_round'] is not None, r['share_of_round'] or 0)) if by_share             else (lambda r: r['insider_value_cad'] or 0)
        rows.sort(key=key, reverse=True)
        return {
            'days': days, 'exchange': exchange or None, 'sort': 'share' if by_share else 'value',
            'rounds_in_window': len(financings), 'rounds_with_insider_take_up': len(rows),
            'rounds': rows[:limit],
            'method': ("An insider's SEDI acquisition under a prospectus or an exemption (or bought privately "
                       "at the round's price) dated from shortly before the announcement to 45 days after the "
                       "close, at the round's price within tolerance, counts as take-up. Values in Canadian "
                       "dollars; share_of_round caps at 1."),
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
        out = {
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
        if self.entitled:
            return out
        # insider_activity_board: stub=('buyers', 'sellers', 'cluster_buys').
        return gate_result(out, stub=('net_buyers', 'net_sellers', 'cluster_buys'))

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
        filings = list(qs.with_price_ok().order_by('-transaction_date', '-tmx_transaction_id')[:limit])
        by_company = (qs.order_by().values('company_id', 'company__name', 'company__ticker_symbol', 'company__slug')
                      .annotate(filings=Count('id'),
                                buys=Count('id', filter=Q(category='open_market', amount__gt=0)),
                                sells=Count('id', filter=Q(category='open_market', amount__lt=0)))
                      .order_by('-filings'))
        out = {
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
        if self.entitled:
            return out
        # insider_people's filings view: stub=('filings',).
        return gate_result(out, stub=('filings',))
