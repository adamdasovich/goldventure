"""
The subscriber CSV exports: what each one is, the filters it takes, and the
builder that produces its rows. docs/DATA_EXPORTS.md §2.3 is the spec for
every column and transform here; §2.0 the owner's decisions behind them.

Every export reads live companies only (active, approved, not deleted), and
no subscriber export carries personal data: no biographies, LinkedIn URLs,
photos, emails or phone numbers, no insider names, insider numbers or
holdings. Officers' names and titles stay (they are on every public profile).
The staff exports (STAFF_EXPORTS) are the exception: the placement portal's
lead list carries the contact details investors gave, and is served to staff
only.

A builder takes (values, user) and returns (header, rows), rows an iterator
of lists. Work that has to happen before the first row (E1's joins) is done
eagerly so a failure is a clean 500 rather than a truncated file; long
results (prices, insiders, releases) come from .iterator() so a stream holds
one chunk at a time.
"""

import bisect
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Callable

from django.conf import settings
from django.db.models import Count, Exists, F, Max, OuterRef, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from core.company_scope import Scope, live_companies
from core.models import (
    Company, CompanyPerson, EconomicStudy, Financing, FinancingStructure, FinancialDocument,
    FinancialDocumentSection, IndexConstituent, IndexDefinition, IndexValue, InsiderFiling,
    InvestmentInterest, MarketData, MetalPrice, NewsRelease, Project, ResourceEstimate, StockPrice,
)
from core.statement_metrics import STATEMENT_KINDS, readable
from core.trading_calendar import is_trading_day, today_et

from .filters import MAX_COMPANIES, Filter, parse

GRAMS_PER_OZ = Decimal('31.1035')
# Listings on the TSX calendar: their holiday- and weekend-stamped price rows
# (written by the feed before it skipped those days) are dropped, as the index
# drops them. ASX and US rows are Yahoo bars on their own calendars.
TSX_CALENDAR = ('tsx', 'tsxv', 'cse')


def _choices(model, field_name):
    return tuple((str(v), str(lbl)) for v, lbl in model._meta.get_field(field_name).choices)


def _labels(model, field_name):
    return dict(_choices(model, field_name))


EXCHANGES = _choices(Company, 'exchange')
COMMODITIES = _choices(Project, 'primary_commodity')
STAGES = _choices(Project, 'project_stage')
EXCHANGE = dict(EXCHANGES)
COMMODITY = dict(COMMODITIES)
STAGE = dict(STAGES)
FIN_TYPES = _choices(Financing, 'financing_type')
FIN_TYPE = dict(FIN_TYPES)
FIN_STATUS = _labels(Financing, 'status')
STRUCT_KIND = _labels(FinancingStructure, 'kind')
RELEASE_TYPES = _choices(NewsRelease, 'release_type')
RELEASE_TYPE = dict(RELEASE_TYPES)
ROLE_TYPES = _choices(CompanyPerson, 'role_type')
ROLE_TYPE = dict(ROLE_TYPES)
INSIDER_CATEGORIES = _choices(InsiderFiling, 'category')
INSIDER_CATEGORY = dict(INSIDER_CATEGORIES)
RES_CATEGORY = _labels(ResourceEstimate, 'category')
RES_STANDARD = _labels(ResourceEstimate, 'standard')
STUDY_TYPE = _labels(EconomicStudy, 'study_type')
DOC_KIND = _labels(FinancialDocument, 'doc_kind')

METALS = (('XAU', 'Gold'), ('XAG', 'Silver'), ('XPT', 'Platinum'), ('XPD', 'Palladium'),
          ('CU', 'Copper'), ('NI', 'Nickel'), ('LI', 'Lithium'), ('CO', 'Cobalt Hydroxide'),
          ('REE', 'Rare Earths (neodymium)'), ('U', 'Uranium'))

ROUND_CURRENCY = '(round currency, usually CAD)'


def _blank(v):
    return '' if v is None else v


def _yes(v):
    return 'yes' if v else ''


def _pct(now, then):
    if now is None or not then:
        return None
    return round((float(now) / float(then) - 1) * 100, 2)


def _profile(company_id):
    return f'{settings.SITE_URL.rstrip("/")}/companies/{company_id}'


def _days_ago(days):
    return lambda: today_et() - timedelta(days=days)


# --- shared filters and the company scope ---------------------------------------

def f_watchlist():
    return Filter('watchlist', 'My watchlist only', 'bool', default=False,
                  help='Only the companies on your watchlists.')


def f_companies():
    return Filter('companies', 'Companies', 'companies',
                  help='Pick companies, or leave empty for all of them.')


def f_since(days=None, label='From'):
    note = ('The last 12 months by default; clear it for all history.' if days == 365
            else f'The last {days} days by default; clear it for all history.' if days else '')
    return Filter('since', label, 'date', default=_days_ago(days) if days else None, help=note)


def f_until(label='To'):
    return Filter('until', label, 'date')


def _date_window(qs, field_name, values):
    if values.get('since'):
        qs = qs.filter(**{f'{field_name}__gte': values['since']})
    if values.get('until'):
        qs = qs.filter(**{f'{field_name}__lte': values['until']})
    return qs


# --- E1 company snapshot --------------------------------------------------------

from core.us_listing import US_MARKETS  # noqa: E402

COMPANY_HEADER = [
    'Company', 'Ticker', 'Exchange', 'Primary Commodity', 'Flagship Project', 'Flagship Stage',
    'Flagship Country', 'Active Projects', 'HQ Country', 'CEO', 'Last Close', 'Close Date', 'Currency',
    'Change 1M %', 'Change 3M %', 'Change YTD %', '52W High', '52W Low', 'Avg Daily Value 30D',
    'Shares Outstanding', 'Shares As Of', 'Market Cap (USD)', 'Cash', 'Working Capital',
    'Balance Sheet Date', 'Going-Concern Note', 'Financings Open', 'Financings 12M',
    f'Raised 12M {ROUND_CURRENCY}', 'Last Financing Announced', f'Last Financing Amount {ROUND_CURRENCY}',
    'Insider Net 90D (CAD)', 'Insider Buys 90D', 'Insider Sells 90D', 'JMI Indexes', 'Releases 90D',
    'Last Release', 'Website', 'Profile URL',
    # Added 2026-12-09, last so that no earlier column moved: the symbol the
    # company's own releases state for the United States (core/us_listing.py).
    'US Symbol', 'US Market',
]


def latest_balance_sheets(company_ids):
    """{company_id: (period_end, metrics)}: the newest stored statement whose
    figures read, from the newest three with a balance-sheet section (the
    profile tab's rule, views/company_tabs._latest_balance_sheet). A
    candidate with no stored figures uses up one of the three, as an
    unreadable one does there."""
    out, tried = {}, defaultdict(int)
    docs = (FinancialDocument.objects
            .filter(Exists(FinancialDocumentSection.objects.filter(
                        financial_document=OuterRef('pk'), section_type='balance_sheet')),
                    company_id__in=company_ids, status='processed', doc_kind__in=STATEMENT_KINDS)
            .order_by('company_id', F('period_end').desc(nulls_last=True), '-processed_at')
            .values_list('company_id', 'period_end', 'statement_metrics'))
    for cid, period_end, metrics in docs:
        if cid in out or tried[cid] >= 3:
            continue
        tried[cid] += 1
        if readable(metrics):
            out[cid] = (period_end, metrics)
    return out


def build_companies(values, user):
    from core.insider_signals import net_by_company

    scope = Scope(user, values)
    today = today_et()

    indexes = defaultdict(list)
    for cid, code in (IndexConstituent.objects
                      .filter(company_id__in=scope.ids, effective_to__isnull=True, index__is_published=True)
                      .values_list('company_id', 'index__code')):
        indexes[cid].append(code)

    stages = values.get('stage')
    country = (values.get('country') or '').lower()
    mcap_min = values.get('mcap_min')
    mcap_max = values.get('mcap_max')

    def flagship_of(c):
        return next((p for p in c.active_projects if p.is_flagship), None)

    def wanted(c):
        flagship = flagship_of(c)
        if stages and (not flagship or flagship.project_stage not in stages):
            return False
        if country and country not in (c.headquarters_country or '').lower() \
                and not (flagship and country in (flagship.country or '').lower()):
            return False
        mcap_m = c.market_cap_usd / Decimal(1_000_000) if c.market_cap_usd is not None else None
        if mcap_min is not None and (mcap_m is None or mcap_m < mcap_min):
            return False
        if mcap_max is not None and (mcap_m is None or mcap_m > mcap_max):
            return False
        return not values.get('jmi') or bool(indexes.get(c.id))

    # The screen runs first, so the 400 days of prices and the rest below
    # are read for the companies the file lists, not for every live one.
    companies = [c for c in scope.companies.values() if wanted(c)]
    ids = [c.id for c in companies]

    prices = defaultdict(list)
    for cid, d, close, vol, cur in (StockPrice.objects
                                    .filter(company_id__in=ids, date__gte=today - timedelta(days=400),
                                            close_price__gt=0)
                                    .order_by('company_id', 'date')
                                    .values_list('company_id', 'date', 'close_price', 'volume', 'currency')):
        # The feed stamps a row on a TSX holiday too; the prices export
        # drops those, and so must the last close and the returns here.
        if scope[cid].exchange in TSX_CALENDAR and not is_trading_day(d):
            continue
        prices[cid].append((d, close, vol, cur))

    financings = defaultdict(lambda: {'open': 0, 'n12': 0, 'sum12': Decimal(0), 'last': None})
    for f in (Financing.objects.filter(is_deleted=False, company_id__in=ids).order_by('announced_date')
              .values('company_id', 'announced_date', 'amount_raised_usd', 'is_closed', 'status')):
        agg = financings[f['company_id']]
        if not f['is_closed'] and f['status'] != 'cancelled':
            agg['open'] += 1
        if f['announced_date'] >= today - timedelta(days=365):
            agg['n12'] += 1
            agg['sum12'] += f['amount_raised_usd'] or 0
        agg['last'] = f
    insiders = net_by_company(ids)
    releases = {r['company_id']: r for r in NewsRelease.objects.filter(company_id__in=ids).order_by()
                .values('company_id')
                .annotate(n90=Count('id', filter=Q(release_date__gte=today - timedelta(days=90))),
                          last=Max('release_date'))}
    sheets = latest_balance_sheets(ids)
    year_start = today.replace(month=1, day=1) - timedelta(days=1)

    def close_on_or_before(series, day):
        i = bisect.bisect_right([s[0] for s in series], day) - 1
        return series[i][1] if i >= 0 else None

    def rows():
        for c in companies:
            flagship = flagship_of(c)
            series = prices.get(c.id, [])
            last = series[-1] if series else None
            year = [s for s in series if s[0] >= today - timedelta(days=365)]
            recent = [s for s in series if s[0] >= today - timedelta(days=30) and s[2]]
            adv = round(statistics.mean(float(s[1]) * s[2] for s in recent)) if recent else None
            fin = financings.get(c.id)
            ins = insiders.get(c.id) or {}
            rel = releases.get(c.id) or {}
            period_end, metrics = sheets.get(c.id, (None, {}))
            concern = metrics.get('material_uncertainty')
            yield [
                c.name, c.ticker_symbol, EXCHANGE.get(c.exchange, c.exchange), COMMODITY.get(c.commodity, ''),
                flagship.name if flagship else '', STAGE.get(flagship.project_stage, '') if flagship else '',
                flagship.country if flagship else '', len(c.active_projects), c.headquarters_country,
                c.ceo_name,
                last[1] if last else None, last[0] if last else None, last[3] if last else None,
                _pct(last[1], close_on_or_before(series, last[0] - timedelta(days=30))) if last else None,
                _pct(last[1], close_on_or_before(series, last[0] - timedelta(days=91))) if last else None,
                _pct(last[1], close_on_or_before(series, year_start)) if last else None,
                max((s[1] for s in year), default=None), min((s[1] for s in year), default=None), adv,
                c.shares_outstanding, c.shares_outstanding_as_of, c.market_cap_usd,
                metrics.get('cash'), metrics.get('working_capital'), period_end,
                '' if concern is None else ('yes' if concern else 'no'),
                fin['open'] if fin else 0, fin['n12'] if fin else 0, fin['sum12'] if fin else 0,
                fin['last']['announced_date'] if fin and fin['last'] else None,
                fin['last']['amount_raised_usd'] if fin and fin['last'] else None,
                ins.get('net_value'), ins.get('buy_count', 0), ins.get('sell_count', 0),
                ' '.join(sorted(indexes.get(c.id, []))), rel.get('n90', 0), rel.get('last'),
                c.website, _profile(c.id),
                c.us_symbol, US_MARKETS.get(c.us_market, '') if c.us_symbol else '',
            ]

    return COMPANY_HEADER, rows()


# --- E2 press releases ----------------------------------------------------------

RELEASE_HEADER = ['Date', 'Company', 'Ticker', 'Type', 'Title', 'Summary', 'Material', 'Project',
                  'Release URL', 'Profile URL']


def build_releases(values, user):
    scope = Scope(user, values, exchange=None)
    qs = _date_window(NewsRelease.objects.filter(company_id__in=scope.ids), 'release_date', values)
    if values.get('types'):
        qs = qs.filter(release_type__in=values['types'])
    if values.get('material'):
        qs = qs.filter(is_material=True)
    qs = qs.order_by('-release_date', '-id')
    full_text = bool(values.get('full_text'))
    cols = ['company_id', 'release_date', 'release_type', 'title', 'summary', 'is_material',
            'project__name', 'url']
    if full_text:
        cols.append('full_text')
        # Uncapped only for a hand-picked set: companies or a watchlist, at
        # most MAX_COMPANIES of them. A watchlist has no size limit, so one
        # holding every company would otherwise be the whole archive.
        picked = values.get('companies') or values.get('watchlist')
        if not (picked and len(scope.ids) <= MAX_COMPANIES):
            qs = qs[:settings.EXPORT_LIMITS['fulltext_max_rows']]
    header = RELEASE_HEADER + (['Full Text'] if full_text else [])

    def rows():
        for r in qs.values(*cols).iterator(chunk_size=200):
            c = scope[r['company_id']]
            row = [r['release_date'], c.name, c.ticker_symbol, RELEASE_TYPE.get(r['release_type'], ''),
                   r['title'], r['summary'], _yes(r['is_material']), r['project__name'], r['url'],
                   _profile(c.id)]
            if full_text:
                row.append(r['full_text'])
            yield row

    return header, rows()


# --- E3 financings --------------------------------------------------------------

ROUND_HEADER = [
    'Company', 'Ticker', 'Exchange', 'Primary Commodity', 'Type', 'Status', 'LIFE', 'Announced',
    'Closing Date (expected while open)', 'Days To Close', f'Original Amount {ROUND_CURRENCY}',
    f'Amount {ROUND_CURRENCY}', f'Closed To Date {ROUND_CURRENCY}', 'Price Per Security', 'Securities',
    'Structure', 'Warrants', 'Warrants Per Unit', 'Warrant Strike', 'Warrant Expiry', 'Lead Agent',
    'Upsized', 'Tranches', 'Insider Take-up (CAD)', 'Insiders Participating', 'Use Of Proceeds',
    'Press Release', 'Profile URL',
]
STRUCTURE_HEADER = [
    'Company', 'Ticker', 'Exchange', 'Announced', 'Status', 'Round Type', 'Security',
    f'Amount {ROUND_CURRENCY}', 'Price', 'Securities', 'Warrants Per Unit', 'Warrant Strike',
    'Warrant Expiry', 'LIFE', 'Press Release', 'Profile URL',
]


def build_financings(values, user):
    from core.insider_signals import participation_by_financing

    scope = Scope(user, values)
    qs = _date_window(Financing.objects.filter(is_deleted=False, company_id__in=scope.ids),
                      'announced_date', values)
    status = values.get('status')
    if status == 'open':
        qs = qs.filter(is_closed=False).exclude(status='cancelled')
    elif status == 'closed':
        qs = qs.filter(is_closed=True)
    if values.get('types'):
        qs = qs.filter(financing_type__in=values['types'])
    if values.get('min_amount') is not None:
        qs = qs.filter(amount_raised_usd__gte=values['min_amount'])
    fins = list(qs.prefetch_related('structures', 'amendments').order_by('-announced_date', '-id'))

    if values.get('view') == 'structures':
        def structure_rows():
            for f in fins:
                c = scope[f.company_id]
                for s in f.structures.all():
                    yield [c.name, c.ticker_symbol, EXCHANGE.get(c.exchange, c.exchange), f.announced_date,
                           FIN_STATUS.get(f.status, f.status), FIN_TYPE.get(f.financing_type, ''),
                           STRUCT_KIND.get(s.kind, s.kind), s.amount, s.price, s.securities_count,
                           s.warrants_per_unit, s.warrant_strike_price, s.warrant_expiry_date,
                           _yes(f.is_life), f.press_release_url, _profile(c.id)]
        return STRUCTURE_HEADER, structure_rows()

    take_up = participation_by_financing(fins)

    def rows():
        for f in fins:
            c = scope[f.company_id]
            structures = list(f.structures.all())
            amendments = list(f.amendments.all())
            # The flat strike / expiry columns come from the first units
            # structure (sync_legacy_columns), so the coverage must as well:
            # a hard-dollar share tranche listed first has no warrants.
            first_units = next((s for s in structures if s.is_units), None)
            p = take_up.get(f.id) or {}
            # The column holds the tranches' sum, which only a round closed
            # in tranches has; a round closed in one piece has closed its
            # whole amount, and was left blank until 2026-12-03.
            closed_to_date = f.amount_closed_to_date
            if closed_to_date is None and f.is_closed:
                closed_to_date = f.amount_raised_usd
            yield [
                c.name, c.ticker_symbol, EXCHANGE.get(c.exchange, c.exchange), COMMODITY.get(c.commodity, ''),
                FIN_TYPE.get(f.financing_type, ''), FIN_STATUS.get(f.status, f.status), _yes(f.is_life),
                f.announced_date, f.closing_date,
                (f.closing_date - f.announced_date).days if f.closing_date else None,
                f.original_amount, f.amount_raised_usd, closed_to_date, f.price_per_share,
                # Every class the round sold: `shares_issued` is the first
                # structure's count alone (sync_legacy_columns).
                f.securities_issued, ' + '.join(STRUCT_KIND.get(s.kind, s.kind) for s in structures),
                _yes(f.has_warrants), first_units.warrants_per_unit if first_units else None,
                f.warrant_strike_price, f.warrant_expiry_date, f.lead_agent,
                _yes(any(a.kind == 'upsize' for a in amendments)),
                sum(1 for a in amendments if a.kind == 'tranche'),
                p.get('value'), p.get('insiders'), (f.use_of_proceeds or '')[:500],
                f.press_release_url, _profile(c.id),
            ]

    return ROUND_HEADER, rows()


# --- E4 projects, resources, studies --------------------------------------------

PROJECT_HEADER = [
    'Company', 'Ticker', 'Project', 'Flagship', 'Stage', 'Commodity', 'Country', 'Province/State',
    'Ownership %', 'Last Drill Program', 'Resource Effective Date', 'Standard',
    'M&I Tonnes', 'M&I Au g/t', 'M&I Au oz', 'M&I Ag oz', 'M&I Cu %',
    'Inferred Tonnes', 'Inferred Au g/t', 'Inferred Au oz', 'Inferred Ag oz', 'Inferred Cu %',
    'P&P Tonnes', 'P&P Au oz', 'Study', 'Study Date', 'Study Currency', 'NPV5 (M)', 'IRR %', 'Payback (yrs)',
    'Initial Capex (M)', 'AISC (USD/oz)', 'Mine Life (yrs)', 'Annual Production (oz)',
    'Gold Price Assumption (USD/oz)', 'Profile URL',
]
ESTIMATE_HEADER = [
    'Company', 'Ticker', 'Project', 'Category', 'Standard', 'Effective Date', 'Report Date', 'Tonnes',
    'Au g/t', 'Au oz', 'Ag g/t', 'Ag oz', 'Cu %', 'Cut-off Grade', 'Report URL', 'Profile URL',
]


def _weighted_grade(rows, attr):
    lines = [e for e in rows if getattr(e, attr) is not None and e.tonnes]
    tonnes = sum(e.tonnes for e in lines)
    return round(sum(e.tonnes * getattr(e, attr) for e in lines) / tonnes, 3) if tonnes else None


def pivot_resources(estimates):
    """The latest effective date's lines as M&I / Inferred / P&P totals. M&I
    is the `mni` line where one exists, else measured + indicated. Grades are
    the stored grades, tonnage-weighted across combined lines; Au g/t is
    computed from ounces and tonnes only when no line stores one. (Computing
    it always turned a stored-tonnage error into a 244 g/t M&I for True North,
    2026-11-04: 140,000 t against 1.1 Moz at 4.11 g/t.)"""
    if not estimates:
        return None
    latest = max(e.effective_date for e in estimates)
    lines = [e for e in estimates if e.effective_date == latest]
    has_mni = any(e.category == 'mni' for e in lines)
    groups = {'mi': [], 'inf': [], 'pp': []}
    for e in lines:
        if e.category == 'inferred':
            groups['inf'].append(e)
        elif e.category in ('proven', 'probable'):
            groups['pp'].append(e)
        elif e.category == 'mni' or (not has_mni and e.category in ('measured', 'indicated')):
            groups['mi'].append(e)
    out = {'date': latest, 'standard': RES_STANDARD.get(lines[0].standard, lines[0].standard)}
    for key, rows in groups.items():
        tonnes = sum((e.tonnes or 0) for e in rows)
        au = sum((e.gold_ounces or 0) for e in rows)
        ag = sum((e.silver_ounces or 0) for e in rows)
        au_gpt = _weighted_grade(rows, 'gold_grade_gpt')
        if au_gpt is None and tonnes and au:
            au_gpt = round(au * GRAMS_PER_OZ / tonnes, 3)
        out[key] = {
            'tonnes': tonnes or None,
            'au_oz': au or None,
            'au_gpt': au_gpt,
            'ag_oz': ag or None,
            'cu_pct': _weighted_grade(rows, 'copper_grade_pct'),
        }
    return out


def build_projects(values, user):
    scope = Scope(user, values, exchange=None, commodity=None)
    qs = Project.objects.filter(is_active=True, company_id__in=scope.ids)
    if values.get('commodity'):
        qs = qs.filter(primary_commodity__in=values['commodity'])
    if values.get('stage'):
        qs = qs.filter(project_stage__in=values['stage'])
    if values.get('country'):
        qs = qs.filter(country__icontains=values['country'])
    if values.get('flagship'):
        qs = qs.filter(is_flagship=True)
    projects = list(qs.prefetch_related('resources', 'economic_studies')
                    .order_by('company__name', '-is_flagship', 'name'))

    if values.get('view') == 'estimates':
        def estimate_rows():
            for p in projects:
                c = scope[p.company_id]
                for e in sorted(p.resources.all(), key=lambda e: (e.effective_date, e.category), reverse=True):
                    yield [c.name, c.ticker_symbol, p.name, RES_CATEGORY.get(e.category, e.category),
                           RES_STANDARD.get(e.standard, e.standard), e.effective_date, e.report_date,
                           e.tonnes, e.gold_grade_gpt, e.gold_ounces, e.silver_grade_gpt, e.silver_ounces,
                           e.copper_grade_pct, e.cutoff_grade, e.report_url, _profile(c.id)]
        return ESTIMATE_HEADER, estimate_rows()

    def rows():
        for p in projects:
            c = scope[p.company_id]
            res = pivot_resources(list(p.resources.all())) or {}
            studies = sorted(p.economic_studies.all(), key=lambda s: s.release_date, reverse=True)
            s = studies[0] if studies else None
            mi, inf, pp = res.get('mi', {}), res.get('inf', {}), res.get('pp', {})
            yield [
                c.name, c.ticker_symbol, p.name, _yes(p.is_flagship), STAGE.get(p.project_stage, ''),
                COMMODITY.get(p.primary_commodity, ''), p.country, p.province_state, p.ownership_percentage,
                p.last_drill_program, res.get('date'), res.get('standard'),
                mi.get('tonnes'), mi.get('au_gpt'), mi.get('au_oz'), mi.get('ag_oz'), mi.get('cu_pct'),
                inf.get('tonnes'), inf.get('au_gpt'), inf.get('au_oz'), inf.get('ag_oz'), inf.get('cu_pct'),
                pp.get('tonnes'), pp.get('au_oz'),
                STUDY_TYPE.get(s.study_type, s.study_type) if s else None, s.release_date if s else None,
                # NPV and capex in the study's own currency (2026-11-29)
                (s.currency or None) if s else None, s.npv_5_usd if s else None, s.irr_percent if s else None, s.payback_years if s else None,
                s.initial_capex_usd if s else None, s.aisc_per_oz if s else None,
                s.mine_life_years if s else None, s.annual_production_oz if s else None,
                s.gold_price_assumption if s else None, _profile(c.id),
            ]

    return PROJECT_HEADER, rows()


# --- E5 cash and working capital history ----------------------------------------

CASH_HEADER = [
    'Company', 'Ticker', 'Period End', 'Period', 'Statement', 'Cash', 'Total Current Assets',
    'Total Current Liabilities', 'Working Capital', 'Currency', 'Going-Concern Note',
    'Cash Change vs Prior Period', 'Filing URL', 'Profile URL',
]


def build_cash(values, user):
    """One row per company and balance-sheet period, from the stored figures
    (core/statement_metrics.py): the newest processed statement of each
    period whose figures read."""
    scope = Scope(user, values, exchange=None, commodity=None)
    kinds = {'annual': ('annual_fs',), 'interim': ('interim_fs',)}.get(values.get('statement'), STATEMENT_KINDS)
    qs = (FinancialDocument.objects
          .filter(company_id__in=scope.ids, status='processed', doc_kind__in=kinds,
                  statement_metrics__isnull=False, period_end__isnull=False)
          .only('id', 'company_id', 'doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end',
                'statement_metrics', 'canonical_url', 'source_url', 'processed_at')
          .order_by('company_id', 'period_end', '-processed_at'))
    if values.get('since'):
        qs = qs.filter(period_end__gte=values['since'])

    per_company = defaultdict(dict)
    for fd in qs:
        if fd.period_end not in per_company[fd.company_id] and readable(fd.statement_metrics):
            per_company[fd.company_id][fd.period_end] = fd

    def rows():
        for cid, c in scope.companies.items():
            periods = per_company.get(cid)
            if not periods:
                continue
            ordered = [periods[d] for d in sorted(periods)]
            prior_cash = {}
            previous = None
            for fd in ordered:
                cash = fd.statement_metrics.get('cash')
                prev = previous.statement_metrics.get('cash') if previous else None
                prior_cash[fd.id] = cash - prev if cash is not None and prev is not None else None
                previous = fd
            for fd in reversed(ordered):
                m = fd.statement_metrics
                concern = m.get('material_uncertainty')
                yield [c.name, c.ticker_symbol, fd.period_end, fd.period_label, DOC_KIND.get(fd.doc_kind, ''),
                       m.get('cash'), m.get('total_current_assets'), m.get('total_current_liabilities'),
                       m.get('working_capital'), m.get('currency'),
                       '' if concern is None else ('yes' if concern else 'no'),
                       prior_cash[fd.id], fd.canonical_url or fd.source_url, _profile(c.id)]

    return CASH_HEADER, rows()


# --- E6 insider activity --------------------------------------------------------

INSIDER_HEADER = [
    'Company', 'Ticker', 'Exchange', 'Transaction Date', 'Filing Date', 'Days To File', 'Insider Role',
    'Ownership', 'Transaction Type', 'Category', 'Security', 'Direction', 'Quantity', 'Unit Price',
    'Currency', 'Value', 'Amendment',
]
INSIDER_MONTHLY_HEADER = [
    'Company', 'Ticker', 'Month', 'Open-Market Buys', 'Open-Market Sells', 'Buy Value (CAD)',
    'Sell Value (CAD)', 'Net (CAD)', 'Placement Take-up (CAD)', 'Insiders Trading',
]


def _private_take_up(qs):
    """Ids of the private trades between holders in `qs` that match one of
    their company's rounds (insider_signals.private_trades_matching_rounds),
    over each company's own span of such trades in the export window."""
    from django.db.models import Max, Min

    from core.insider_signals import private_trades_matching_rounds
    from core.models.insiders import PRIVATE_TRADE

    spans = (qs.filter(PRIVATE_TRADE, category='private', amount__gt=0).order_by()
             .values('company_id').annotate(lo=Min('transaction_date'), hi=Max('transaction_date')))
    out = set()
    for row in spans:
        out |= private_trades_matching_rounds(row['company_id'], row['lo'], row['hi'])
    return out


def build_insiders(values, user):
    """Never names, insider numbers or post-trade holdings (decision 3)."""
    from core.models.insiders import PRIVATE_TRADE
    from core.tasks_insiders import CAD

    scope = Scope(user, values, exchange=None, commodity=None)
    qs = _date_window(InsiderFiling.objects.filter(company_id__in=scope.ids), 'transaction_date', values)

    if values.get('view') == 'monthly':
        # A private trade between holders is not a placement (PRIVATE_TRADE),
        # unless it falls in one of the company's rounds at the round's price:
        # the company summary and the Insider Placement Tracker count that one
        # as the insider's take-up, and so does this column (2026-11-29).
        placement = ~PRIVATE_TRADE
        take_up = _private_take_up(qs)
        if take_up:
            placement = placement | Q(id__in=take_up)
        monthly = (qs.common_shares().by_people().plausible().distinct_trades()
                   .annotate(month=TruncMonth('transaction_date')).order_by()
                   .values('company_id', 'month')
                   .annotate(
                       buys=Count('id', filter=Q(category='open_market', amount__gt=0)),
                       sells=Count('id', filter=Q(category='open_market', amount__lt=0)),
                       buy_value=Sum('market_value', filter=Q(category='open_market', amount__gt=0) & CAD),
                       sell_value=Sum('market_value', filter=Q(category='open_market', amount__lt=0) & CAD),
                       placement_value=Sum('market_value', filter=Q(category='private', amount__gt=0)
                                           & placement & CAD),
                       insiders=Count('insider_number', distinct=True,
                                      filter=Q(category__in=['open_market', 'private'])))
                   .order_by('company__name', 'month'))

        def monthly_rows():
            for r in monthly:
                if not (r['buys'] or r['sells'] or r['placement_value']):
                    continue
                c = scope[r['company_id']]
                bought, sold = r['buy_value'] or 0, r['sell_value'] or 0
                yield [c.name, c.ticker_symbol, r['month'].strftime('%Y-%m'), r['buys'], r['sells'],
                       bought, sold, bought - sold, r['placement_value'], r['insiders']]
        return INSIDER_MONTHLY_HEADER, monthly_rows()

    if values.get('category'):
        qs = qs.filter(category__in=values['category'])
    if values.get('direction') == 'buy':
        qs = qs.filter(amount__gt=0)
    elif values.get('direction') == 'sell':
        qs = qs.filter(amount__lt=0)
    if values.get('min_value') is not None:
        qs = qs.filter(market_value__gte=values['min_value'])
    qs = (qs.order_by('-transaction_date', '-id')
          .values_list('company_id', 'transaction_date', 'filing_date', 'relationship', 'ownership_type',
                       'transaction_type', 'category', 'security_designation', 'amount', 'unit_price',
                       'price_currency', 'market_value', 'is_amendment'))

    def rows():
        for (cid, traded, filed, role, ownership, ttype, category, security, amount, price, currency,
             value, amended) in qs.iterator(chunk_size=5000):
            c = scope[cid]
            yield [c.name, c.ticker_symbol, EXCHANGE.get(c.exchange, c.exchange), traded, filed,
                   (filed - traded).days if filed else None, role, ownership, ttype,
                   INSIDER_CATEGORY.get(category, category), security,
                   'buy' if amount > 0 else ('sell' if amount < 0 else ''), amount, price,
                   currency or 'CAD', value, _yes(amended)]

    return INSIDER_HEADER, rows()


# --- E7 price history -----------------------------------------------------------

PRICE_HEADER = ['Company', 'Ticker', 'Exchange', 'Date', 'Open', 'High', 'Low', 'Close', 'Volume',
                'Change %', 'Value Traded', 'Currency', 'Market Cap (USD)']


def _period_key(d, frequency):
    if frequency == 'weekly':
        iso = d.isocalendar()
        return (iso[0], iso[1])
    return (d.year, d.month)


def build_prices(values, user):
    scope = Scope(user, values, exchange=None, commodity=None)
    qs = _date_window(StockPrice.objects.filter(company_id__in=scope.ids, close_price__gt=0), 'date', values)
    caps = {(cid, d): cap for cid, d, cap in
            _date_window(MarketData.objects.filter(company_id__in=scope.ids, market_cap_usd__isnull=False),
                         'date', values).values_list('company_id', 'date', 'market_cap_usd')}
    qs = (qs.order_by('company_id', 'date')
          .values_list('company_id', 'date', 'open_price', 'high_price', 'low_price', 'close_price',
                       'volume', 'change_percent', 'currency'))
    frequency = values.get('frequency') or 'daily'

    def trading_rows():
        for row in qs.iterator(chunk_size=10000):
            if scope[row[0]].exchange in TSX_CALENDAR and not is_trading_day(row[1]):
                continue
            yield row

    def daily():
        for cid, d, o, h, lo, close, vol, change, cur in trading_rows():
            c = scope[cid]
            yield [c.name, c.ticker_symbol, EXCHANGE.get(c.exchange, c.exchange), d, o, h, lo, close, vol,
                   change, round(close * vol, 2) if vol else None, cur, caps.get((cid, d))]

    def periodic():
        current, bucket, prev_close = None, [], {}

        def emit(rows):
            cid = rows[0][0]
            c = scope[cid]
            close = rows[-1][5]
            highs = [r[3] if r[3] is not None else r[5] for r in rows]
            lows = [r[4] if r[4] is not None else r[5] for r in rows]
            volume = sum(r[6] or 0 for r in rows)
            value = sum((r[5] * r[6]) for r in rows if r[6])
            cap = next((caps[(cid, r[1])] for r in reversed(rows) if (cid, r[1]) in caps), None)
            change = _pct(close, prev_close.get(cid))
            prev_close[cid] = close
            return [c.name, c.ticker_symbol, EXCHANGE.get(c.exchange, c.exchange), rows[-1][1],
                    rows[0][2] if rows[0][2] is not None else rows[0][5], max(highs), min(lows), close,
                    volume, change, round(value, 2) if value else None, rows[-1][8], cap]

        for row in trading_rows():
            key = (row[0], _period_key(row[1], frequency))
            if key != current and bucket:
                yield emit(bucket)
                bucket = []
            current = key
            bucket.append(row)
        if bucket:
            yield emit(bucket)

    return PRICE_HEADER, (daily() if frequency == 'daily' else periodic())


# --- E8 management and board ----------------------------------------------------

PEOPLE_HEADER = ['Company', 'Ticker', 'Name', 'Title', 'Group', 'Director', 'Designations',
                 'Last Verified', 'Profile URL']


def build_people(values, user):
    """Names and titles only: no biographies, LinkedIn, photos or emails."""
    scope = Scope(user, values, exchange=None, commodity=None)
    qs = CompanyPerson.objects.filter(company_id__in=scope.ids, is_current=True, last_seen_at__isnull=False)
    if values.get('groups'):
        qs = qs.filter(role_type__in=values['groups'])
    if values.get('name'):
        qs = qs.filter(full_name__icontains=values['name'])
    qs = (qs.order_by('company__name', 'role_type', 'display_order', 'full_name')
          .values_list('company_id', 'full_name', 'title', 'role_type', 'is_director', 'credentials',
                       'last_verified_at'))

    def rows():
        for cid, name, title, role, director, credentials, verified in qs:
            c = scope[cid]
            yield [c.name, c.ticker_symbol, name, title, ROLE_TYPE.get(role, role), _yes(director),
                   credentials, timezone.localtime(verified).date() if verified else None,
                   _profile(cid)]

    return PEOPLE_HEADER, rows()


# --- E9 metal prices --------------------------------------------------------------

def _metal_unit(symbol):
    unit = (MetalPrice.objects.filter(metal=symbol).order_by('-scraped_at')
            .values_list('unit', flat=True).first()) or ''
    return unit if 'USD' in unit.upper() else f'USD/{unit}' if unit else 'USD'


def build_metals(values, user):
    """The last snapshot of each day, as the /metals charts use it."""
    wanted = [(s, n) for s, n in METALS if not values.get('metals') or s in values['metals']]
    since, until = values.get('since'), values.get('until')
    days = (today_et() - since).days + 1 if since else 3650
    by_day = defaultdict(dict)
    for symbol, _ in wanted:
        for row in MetalPrice.get_daily_series(symbol, days=days):
            if (since and row.day < since) or (until and row.day > until):
                continue
            by_day[row.day][symbol] = row.bid_price
    header = ['Date'] + [f'{name} ({_metal_unit(symbol)})' for symbol, name in wanted]

    def rows():
        for d in sorted(by_day):
            yield [d] + [by_day[d].get(symbol) for symbol, _ in wanted]

    return header, rows()


# --- E10 JMI indexes --------------------------------------------------------------

MEMBER_HEADER = ['Index', 'Company', 'Ticker', 'Exchange', 'Commodity', 'Weight', 'Weighting', 'Shares',
                 'Cap Factor', 'Member Since', 'Profile URL']


def build_indexes(values, user):
    definitions = list(IndexDefinition.objects.filter(is_published=True).order_by('id'))

    if values.get('view') == 'members':
        members = (IndexConstituent.objects
                   .filter(index__in=definitions, effective_to__isnull=True, company__in=live_companies())
                   .select_related('index', 'company').order_by('index_id', '-weight'))

        def member_rows():
            for m in members:
                yield [m.index.name, m.company.name, m.company.ticker_symbol,
                       EXCHANGE.get(m.company.exchange, m.company.exchange), COMMODITY.get(m.commodity, m.commodity),
                       m.weight, m.weighting, m.shares, m.cap_factor, m.effective_from, _profile(m.company_id)]
        return MEMBER_HEADER, member_rows()

    by_day = defaultdict(dict)
    qs = _date_window(IndexValue.objects.filter(index__in=definitions), 'date', values)
    for d, code, level, day_return in qs.values_list('date', 'index__code', 'level', 'day_return'):
        by_day[d][code] = (level, day_return)
    live_from = min((x.live_from for x in definitions if x.live_from), default=None)
    header = (['Date', 'Reconstructed'] + [f'{x.name} Level' for x in definitions]
              + [f'{x.name} Day %' for x in definitions])

    def rows():
        for d in sorted(by_day):
            day = by_day[d]
            yield ([d, _yes(live_from and d < live_from)]
                   + [day.get(x.code, (None, None))[0] for x in definitions]
                   + [_pct_return(day.get(x.code, (None, None))[1]) for x in definitions])

    return header, rows()


def _pct_return(day_return):
    """IndexValue.day_return is a fraction (-0.0513); the file shows percent."""
    return None if day_return is None else round(day_return * 100, 4)


# --- staff exports ------------------------------------------------------------------

INTEREST_HEADER = ['ID', 'User', 'Email', 'Phone', 'Accredited', 'Shares Requested', 'Investment Amount',
                   'Currency', 'Status', 'Term Sheet Confirmed', 'Subscription Agreement Confirmed',
                   'Risk Acknowledged', 'Created At']
INTEREST_STATUS = _labels(InvestmentInterest, 'status')


def build_interests(values, user):
    """The placement portal's lead list for one financing, newest first."""
    qs = (InvestmentInterest.objects.filter(financing_id=int(values['financing']))
          .select_related('user').order_by('-created_at'))

    def rows():
        for i in qs.iterator():
            yield [i.id, i.user.get_full_name() or i.user.username, i.contact_email, i.contact_phone,
                   i.is_accredited_investor, i.shares_requested, i.investment_amount, i.currency,
                   INTEREST_STATUS.get(i.status, i.status), i.term_sheet_confirmed,
                   i.subscription_agreement_confirmed, i.risk_acknowledged, i.created_at]

    return INTEREST_HEADER, rows()


# --- the registry -------------------------------------------------------------------

def f_view(*options, help=''):
    return Filter('view', 'One row per', 'choice', options=options, default=options[0][0], narrows=False,
                  help=help)


# What a column holds, where its name does not say: shown under the page's
# column list for the exports that have it (docs: Data Exports Guide, part 9).
COLUMN_NOTES = {
    'Market Cap (USD)': 'Shares outstanding times the close, in US dollars, on the close date.',
    f'Raised 12M {ROUND_CURRENCY}': 'Every round of the last 12 months, each in its own currency, not converted.',
    f'Amount {ROUND_CURRENCY}': "In the round's own currency, not converted.",
    'Closing Date (expected while open)': 'The expected date until the round closes, then the actual date.',
    'Days To File': 'Days from the trade to its SEDI filing.',
    'Insider Net 90D (CAD)': 'Open-market buying minus selling over the last 90 days.',
    'Going-Concern Note': 'yes when the statement carries a going-concern note.',
    'Cash Change vs Prior Period': 'Cash now minus cash at the previous statement: the burn rate.',
    'Reconstructed': 'yes for days before the indexes went live on 2026-10-13, rebuilt from history.',
}

EXCHANGE_HELP = 'Leave empty for every exchange.'
COMMODITY_HELP = "The company's main commodity, as the JMI indexes assign it."


@dataclass(frozen=True)
class Export:
    key: str
    title: str
    summary: str
    build: Callable
    filters: tuple = ()
    # {view value: header} for the catalog; one entry when there is no view.
    columns: dict = field(default_factory=dict)
    full_text_filter: str = ''
    # 'staff': served to staff and superusers only, never in the public catalog.
    audience: str = 'subscriber'
    # What the file holds with every filter at its default ("The last 12 months").
    covers: str = ''

    def parse(self, query):
        return parse(self.filters, query)

    def view(self, values):
        return values.get('view')

    def log_key(self, values):
        view = self.view(values)
        default = next((f.default_value() for f in self.filters if f.name == 'view'), None)
        return f'{self.key}:{view}' if view and view != default else self.key

    def is_full_text(self, values):
        return bool(self.full_text_filter and values.get(self.full_text_filter))

    def filename(self, values, filtered):
        stamp = today_et().isoformat()
        view = self.log_key(values).split(':', 1)[1] if ':' in self.log_key(values) else ''
        # A required filter names the file: jmi-investment-interests-financing-12-<date>.csv.
        named = ''.join(f'-{f.name}-{values[f.name]}' for f in self.filters if f.required)
        return (f'jmi-{self.key}{named}{"-" + view if view else ""}-{stamp}'
                f'{"-filtered" if filtered else ""}.csv')

    def as_json(self):
        names = {c for header in self.columns.values() for c in header}
        return {
            'key': self.key, 'title': self.title, 'summary': self.summary, 'covers': self.covers,
            'columns': self.columns,
            'column_notes': {c: note for c, note in COLUMN_NOTES.items() if c in names},
            'filters': [f.as_json() for f in self.filters],
            'full_text_filter': self.full_text_filter or None,
        }


EXPORTS = [
    Export(
        'companies', 'Company snapshot',
        'Every live company in one row: listing, commodity, flagship, price moves, market cap, cash, '
        'financings, insider buying, index membership. The screening spreadsheet.',
        build_companies,
        filters=(
            Filter('exchange', 'Exchange', 'multi', EXCHANGES, help=EXCHANGE_HELP),
            Filter('commodity', 'Primary commodity', 'multi', COMMODITIES, help=COMMODITY_HELP),
            Filter('stage', 'Flagship stage', 'multi', STAGES, help="The stage of the company's flagship project."),
            Filter('country', 'Country contains', 'text', help='HQ or flagship country.'),
            Filter('mcap_min', 'Market cap from (USD M)', 'number', help='In millions of US dollars: 50 means $50M.'),
            Filter('mcap_max', 'Market cap to (USD M)', 'number', help='In millions of US dollars: 50 means $50M.'),
            Filter('jmi', 'JMI index members only', 'bool', default=False),
            f_watchlist(), f_companies(),
        ),
        columns={'': COMPANY_HEADER},
        covers='Every company',
    ),
    Export(
        'releases', 'Press releases',
        'The news archive as a table: date, type, title, summary and link for every release. Full '
        'text is optional.',
        build_releases,
        filters=(
            f_since(365), f_until(),
            Filter('types', 'Release type', 'multi', RELEASE_TYPES),
            Filter('commodity', 'Company commodity', 'multi', COMMODITIES, help=COMMODITY_HELP),
            Filter('material', 'Material releases only', 'bool', default=False),
            Filter('full_text', 'Include full text', 'bool', default=False, narrows=False,
                   help='Up to 1,000 releases per file unless filtered to companies or your watchlist '
                        '(200 companies at most). Three full-text files a day.'),
            f_watchlist(), f_companies(),
        ),
        columns={'': RELEASE_HEADER + ['Full Text (optional)']},
        full_text_filter='full_text',
        covers='The last 12 months',
    ),
    Export(
        'financings', 'Financings',
        'Every placement, bought deal and raise: terms, structure, warrants, agent, upsizes, tranches '
        'and insider take-up.',
        build_financings,
        filters=(
            f_view(('rounds', 'Round'), ('structures', 'Security class'),
                   help='Round: one row per financing. Security class: a row for each part of a round, '
                        'such as units, shares and flow-through.'),
            f_since(label='Announced from'), f_until('Announced to'),
            Filter('status', 'Status', 'choice', (('all', 'All'), ('open', 'Open'), ('closed', 'Closed')),
                   default='all'),
            Filter('types', 'Type', 'multi', FIN_TYPES),
            Filter('exchange', 'Exchange', 'multi', EXCHANGES, help=EXCHANGE_HELP),
            Filter('commodity', 'Company commodity', 'multi', COMMODITIES, help=COMMODITY_HELP),
            Filter('min_amount', 'Minimum amount (round currency)', 'number',
                   help="In the round's own currency, usually CAD."),
            f_watchlist(), f_companies(),
        ),
        columns={'rounds': ROUND_HEADER, 'structures': STRUCTURE_HEADER},
        covers='Every round',
    ),
    Export(
        'projects', 'Projects, resources and studies',
        'One row per project with its latest resource (M&I, Inferred, P&P) and latest economic study.',
        build_projects,
        filters=(
            f_view(('projects', 'Project'), ('estimates', 'Resource estimate line'),
                   help='Project: its latest resource and study. Resource estimate line: every M&I, '
                        'Inferred and P&P line.'),
            Filter('commodity', 'Project commodity', 'multi', COMMODITIES, help="The project's own commodity."),
            Filter('stage', 'Stage', 'multi', STAGES),
            Filter('country', 'Country contains', 'text'),
            Filter('flagship', 'Flagship projects only', 'bool', default=False),
            f_watchlist(), f_companies(),
        ),
        columns={'projects': PROJECT_HEADER, 'estimates': ESTIMATE_HEADER},
        covers='Every project',
    ),
    Export(
        'cash', 'Cash and working capital',
        'Cash, current assets and liabilities and working capital from every balance sheet we have read, '
        'with the change in cash since the prior period: the burn rate.',
        build_cash,
        filters=(
            Filter('statement', 'Statements', 'choice',
                   (('all', 'Annual and interim'), ('annual', 'Annual only'), ('interim', 'Interim only')),
                   default='all', help='Annual and interim balance sheets, or one kind.'),
            f_since(label='Period ending from'),
            f_watchlist(), f_companies(),
        ),
        columns={'': CASH_HEADER},
        covers='Every balance sheet read',
    ),
    Export(
        'insiders', 'Insider activity',
        'SEDI insider transactions without names, or the same by company and month. Open-market '
        'trades by default.',
        build_insiders,
        filters=(
            f_view(('transactions', 'Transaction'), ('monthly', 'Company and month'),
                   help='Transaction: each SEDI filing. Company and month: buys, sells and net per company '
                        'per month.'),
            f_since(365), f_until(),
            Filter('category', 'Category', 'multi', INSIDER_CATEGORIES, default=('open_market',),
                   help='Open-market trades by default; clear it for every category. Transactions only.'),
            Filter('direction', 'Direction', 'choice', (('all', 'Buys and sells'), ('buy', 'Buys'),
                                                         ('sell', 'Sells')), default='all',
                   help='Transactions only.'),
            Filter('min_value', 'Minimum value (CAD)', 'number', help='Transactions only.'),
            f_watchlist(), f_companies(),
        ),
        columns={'transactions': INSIDER_HEADER, 'monthly': INSIDER_MONTHLY_HEADER},
        covers='The last 12 months, open-market trades',
    ),
    Export(
        'prices', 'Price history',
        'Open, high, low, close, volume and market cap, daily, weekly or monthly.',
        build_prices,
        filters=(
            f_since(365), f_until(),
            Filter('frequency', 'Frequency', 'choice', (('daily', 'Daily'), ('weekly', 'Weekly'),
                                                         ('monthly', 'Monthly')), default='daily',
                   narrows=False,
                   help='Weekly runs Monday to Sunday, monthly by calendar month: first open, highest high, '
                        'lowest low, last close, total volume.'),
            f_watchlist(), f_companies(),
        ),
        columns={'': PRICE_HEADER},
        covers='The last 12 months, daily',
    ),
    Export(
        'management', 'Management and board',
        'Directors, executives, technical teams and advisors: names, titles and designations only.',
        build_people,
        filters=(
            Filter('groups', 'Group', 'multi', ROLE_TYPES),
            Filter('name', 'Name contains', 'text'),
            f_watchlist(), f_companies(),
        ),
        columns={'': PEOPLE_HEADER},
        covers='Everyone current',
    ),
    Export(
        'metals', 'Metal prices',
        'One row per day, one column per metal, in US dollars.',
        build_metals,
        filters=(
            f_since(), f_until(),
            Filter('metals', 'Metals', 'multi', METALS, help='Leave empty for all ten.'),
        ),
        columns={'': ['Date'] + [name for _, name in METALS]},
        covers='Full history',
    ),
    Export(
        'indexes', 'JMI indexes',
        'Daily levels of the five Junior Mining Indexes, or their current members with weights.',
        build_indexes,
        filters=(
            f_view(('levels', 'Day (levels)'), ('members', 'Member'),
                   help="Day: the five index levels. Member: today's constituents and weights."),
            f_since(label='Levels from'), f_until('Levels to'),
        ),
        columns={'levels': ['Date', 'Reconstructed', '<index> Level ...', '<index> Day % ...'],
                 'members': MEMBER_HEADER},
        covers='Full history',
    ),
]

# Not in the public catalog; views/exports.py serves them to staff only.
STAFF_EXPORTS = [
    Export(
        'investment-interests', 'Investment interests',
        'Everyone who registered interest in one financing on the placement portal, with the contact '
        'details they gave for follow-up.',
        build_interests,
        filters=(Filter('financing', 'Financing', 'number', narrows=False, required=True),),
        columns={'': INTEREST_HEADER},
        audience='staff',
    ),
]

BY_KEY = {e.key: e for e in EXPORTS + STAFF_EXPORTS}


def get(key):
    return BY_KEY.get(key)


def title_for(log_key):
    """'financings:structures' -> 'Financings (one row per security class)';
    'tool:peer-comparison' -> 'Investor tool: peer-comparison'."""
    if log_key.startswith('tool:'):
        return f'Investor tool: {log_key[5:]}'
    key, _, view = log_key.partition(':')
    export = BY_KEY.get(key)
    if not export:
        return log_key
    if not view:
        return export.title
    labels = next((dict(f.options) for f in export.filters if f.name == 'view'), {})
    return f'{export.title} (one row per {labels.get(view, view).lower()})'
