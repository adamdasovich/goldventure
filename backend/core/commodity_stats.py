"""
Figures for a commodity page (/companies/commodity/<slug>), computed from the
platform's tables (SEO plan of 2026-12-09: the copper page was 819 words of
server HTML with 110 h2 headings, one per company card, at position 30.9).

The companies are the commodity list's own: active, not deleted, approved,
holding a project whose primary commodity is one of the facet's values (the
`companies/?commodity=` filter of CompanyViewSet). For them:

- how many are listed on each exchange;
- how many hold a resource estimate on a project of that commodity;
- the rounds they closed in the 90 days to today (Toronto's day), equity
  (Financing.EQUITY_TYPES) apart from debt, since a loan facility outweighs
  many placements (financing flow, 2026-12-02);
- their five newest releases (the public lists' rows, NewsRelease.shown_q)
  and five newest closed equity rounds;
- for gold, silver and copper, the five largest resources on file, one
  project a company: each project's newest estimate through the Grade Ranker's summarize_resources
  (Measured, Indicated and Inferred; reserves not added), contained ounces
  for gold and silver, contained copper (tonnes x grade) for copper.

Amounts are Canadian dollars, as the financing table stores them.

With `exchange` (tsx, tsxv, cse, asx) the same figures for the companies of
the list whose home listing is that exchange: the commodity x exchange pages
(/companies/commodity/<slug>/<exchange>, 2026-12-09).
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from decimal import Decimal

ROUND_DAYS = 90
NEWEST = 5
LARGEST = 5
METALS_WITH_CONTAINED = ('gold', 'silver', 'copper')
EXCHANGES = ('tsx', 'tsxv', 'cse', 'asx')


def _companies(commodities, exchange: str = ''):
    from core.models import Company
    values = sorted({c.strip().lower() for c in commodities if c and c.strip()})
    companies = Company.objects.filter(is_active=True, is_deleted=False, approval_status='approved',
                                       projects__primary_commodity__in=values)
    if exchange:
        companies = companies.filter(exchange__iexact=exchange)
    return companies.distinct(), values


def _company_ref(c) -> dict:
    return {'id': c.id, 'name': c.name, 'slug': c.slug or None,
            'ticker': c.ticker_symbol or None, 'exchange': c.exchange or None,
            'website': c.website or None}


def largest_resources(company_ids, metal: str, limit: int = LARGEST) -> list[dict]:
    from core.models import Project
    from core.views.investor_tools import summarize_resources

    rows = []
    for p in (Project.objects.filter(company_id__in=company_ids, is_active=True, primary_commodity=metal)
              .select_related('company').prefetch_related('resources')):
        resources = list(p.resources.all())
        dated = [r for r in resources if r.report_date]
        if dated:
            newest = max(r.report_date for r in dated)
            resources = [r for r in dated if r.report_date == newest]
        if not resources:
            continue
        s = summarize_resources(resources, metal)
        if s is None:
            continue
        if metal == 'copper':
            contained = s['tonnes'] * s['grade'] / 100 if s['grade'] else 0
            unit = 't Cu'
        else:
            contained = s['ounces']
            unit = 'oz Au' if metal == 'gold' else 'oz Ag'
        if not contained:
            continue
        rows.append({
            'project_id': p.id, 'project': p.name, 'company': _company_ref(p.company),
            'contained': round(contained), 'unit': unit,
            'grade': round(s['grade'], 3) if s['grade'] else None, 'grade_unit': s['grade_unit'],
            'categories': s['categories'],
            'report_date': s['report_date'].isoformat() if s['report_date'] else None,
        })
    rows.sort(key=lambda r: -r['contained'])
    # One project a company: a project stored twice under two names (ATEX's
    # "Valeriano Copper-Gold Project" and "Valeriano Project", 2026-12-09)
    # took two of the five places.
    seen, out = set(), []
    for r in rows:
        if r['company']['id'] in seen:
            continue
        seen.add(r['company']['id'])
        out.append(r)
    return out[:limit]


def summary(commodities, metal: str = '', today=None, exchange: str = '') -> dict:
    from core.models import Financing, NewsRelease, ResourceEstimate
    from core.trading_calendar import today_et

    today = today or today_et()
    exchange = exchange if exchange in EXCHANGES else ''
    companies, values = _companies(commodities, exchange)
    rows = list(companies.only('id', 'name', 'slug', 'ticker_symbol', 'exchange', 'website'))
    ids = [c.id for c in rows]
    by_exchange = Counter((c.exchange or '').lower() or 'unlisted' for c in rows)
    with_resources = (ResourceEstimate.objects.filter(project__company_id__in=ids,
                                                      project__primary_commodity__in=values)
                      .values('project__company_id').distinct().count())

    since = today - timedelta(days=ROUND_DAYS)
    closed = Financing.objects.filter(company_id__in=ids, is_deleted=False, status='closed',
                                      closing_date__gt=since, closing_date__lte=today)
    equity = closed.filter(financing_type__in=Financing.EQUITY_TYPES)
    debt = closed.filter(financing_type='debt')

    def total(qs):
        return float(sum((f.amount_raised_usd or Decimal(0)) for f in qs.only('amount_raised_usd')))

    releases = (NewsRelease.objects.filter(company_id__in=ids).filter(NewsRelease.shown_q())
                .select_related('company').order_by('-release_date', '-id')[:NEWEST])
    newest_rounds = (equity.select_related('company').order_by('-closing_date', '-id')[:NEWEST])

    return {
        'as_of': today.isoformat(),
        'exchange': exchange or None,
        'companies': len(rows),
        'by_exchange': dict(by_exchange.most_common()),
        'with_resources': with_resources,
        'rounds_since': (since + timedelta(days=1)).isoformat(),
        'equity_rounds': equity.count(),
        'equity_total': total(equity),
        'debt_rounds': debt.count(),
        'debt_total': total(debt),
        'newest_releases': [{
            'id': r.id, 'title': r.title, 'date': r.release_date.isoformat() if r.release_date else None,
            'url': r.url, 'company': _company_ref(r.company),
        } for r in releases],
        'newest_rounds': [{
            'id': f.id, 'type': f.financing_type, 'closing_date': f.closing_date.isoformat(),
            'amount': float(f.amount_raised_usd or 0), 'release_url': f.press_release_url or None,
            'company': _company_ref(f.company),
        } for f in newest_rounds],
        'largest': largest_resources(ids, metal) if metal in METALS_WITH_CONTAINED else [],
        'largest_metal': metal if metal in METALS_WITH_CONTAINED else None,
    }
