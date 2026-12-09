"""
The consolidated tools Ask Socrates reasons with (2026-10-14).

Fifty-four tools, seven of them overlapping ways to read news and six to
read documents, made the model wander: a "what did X just report" answer
averaged 6-12 calls and one screener-shaped question took 21 calls and
198k tokens because no tool could list producers. These seven replace
twenty-nine of the old ones (tool_registry.py has the list):

  company_dossier      one company in one call: identity, market, projects,
                       resources, latest releases, financings, insiders,
                       people, documents
  screen_companies     the screener: stage, commodity, country, exchange,
                       cap band, study stage, insider net buying; sorted,
                       limited
  news_search          releases by company, keyword, date, type; keyword
                       (full-text index) or semantic; summaries, snippets,
                       and a quick body fetch for the top rows without text
  news_read_release    one release's full text, fetched on demand when the
                       row has none
  documents_search     technical reports, financial filings, corporate
                       presentations and fact sheets, information circulars,
                       by meaning (presentations and circulars since 2026-11-30)
  documents_list       the catalogue of a company's documents, with dates
  industry_news        trade-press articles, latest or by keyword

Each handler composes the server that owns the data (mining_data,
financial_data, ni43101_reports, insiders_tools, news_content_processor),
so the search logic stays in one place.
"""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from django.db.models import Count, F, Q
from django.utils import timezone

from .base import BaseMCPServer
from .data_filter import page_of, source_block

logger = logging.getLogger(__name__)

ON_DEMAND_FETCHES = 2          # releases without text fetched inside one news_search
MAX_ID_LIST = 10000            # ids shipped in an IN list before the regex goes back into the OR
MAX_COUNTED_MATCHES = 1000     # news_search counts matches exactly up to here, then reports the cap
ON_DEMAND_BUDGET_S = 9.0       # wall clock for all of them together
SNIPPET_WIDTH = 220

# documents_search's section_type values: a financial filing's statements,
# and an information circular's sections (CircularSection.SECTION_TYPE_CHOICES).
FINANCIAL_SECTIONS = ('balance_sheet', 'income_statement', 'cash_flow', 'mda', 'notes')
CIRCULAR_SECTIONS = ('voting', 'business', 'director_nominees', 'exec_comp', 'equity_plans',
                     'governance', 'audit_committee', 'interests', 'special_business')
# Passages per kind in a search of every kind: decks and circulars are a
# company's few dozen chunks beside its reports' hundreds.
ALL_KINDS_SIDE_RESULTS = 3
# A deck on file this many days old gets a note to look at the site.
DECK_STALE_NOTE_DAYS = 120


def _iso(d) -> Optional[str]:
    return d.isoformat() if d else None


def _f(v) -> Optional[float]:
    return float(v) if v is not None else None


def _parse_day(value, name: str):
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        raise ValueError(f'{name} must be YYYY-MM-DD')


def _snippet(text: str, terms: List[str], width: int = SNIPPET_WIDTH) -> str:
    """The first passage of `text` around any of `terms`, else its start."""
    if not text:
        return ''
    flat = ' '.join(text.split())
    for term in terms:
        m = re.search(r'\b' + re.escape(term) + r'\b', flat, re.I)
        if m:
            lo, hi = max(0, m.start() - width), min(len(flat), m.end() + width)
            return ('...' if lo else '') + flat[lo:hi] + ('...' if hi < len(flat) else '')
    return flat[:width * 2] + ('...' if len(flat) > width * 2 else '')


def url_matches(candidate: str, stored: str) -> bool:
    """Whether a release URL the model typed names the stored one: same
    scheme and host, and the stored path begins with the candidate's path at
    a segment boundary. A bare scheme+host (or a path of no segments) is
    refused: the old ``istartswith`` on a short prefix returned whichever
    of the company's releases sorted first (audit 2026-10-24)."""
    try:
        a, b = urlsplit((candidate or '').strip()), urlsplit((stored or '').strip())
    except ValueError:
        return False
    if not a.scheme or not a.netloc:
        return False
    if (a.scheme.lower(), a.netloc.lower()) != (b.scheme.lower(), b.netloc.lower()):
        return False
    pa, pb = a.path.rstrip('/'), b.path.rstrip('/')
    if not pa.strip('/'):
        return False
    return pb == pa or pb.startswith(pa + '/')


class SocratesToolsServer(BaseMCPServer):

    def __init__(self, company_id: int = None, user=None):
        self._servers: Dict[str, Any] = {}
        # Passed on, not set before: BaseMCPServer.__init__ assigns both, and
        # called bare it set them to None, so every sub-server the dossier
        # built had no reader and the insiders block was gated as for a
        # signed-out caller, beta or not (2026-11-29).
        super().__init__(company_id, user)

    # ------------------------------------------------------------ servers
    def _server(self, name: str):
        # A sub-server gets the reader, never the chat's company. These tools
        # name their company on every sub-server call, or name none to mean
        # every company; a sub-server's own default scope would narrow the
        # second kind. NI43101ReportsServer._resolve_company falls back on it,
        # so once 2fcfdf7f passed the scope on, documents_search with no
        # company searched technical reports everywhere and financial filings
        # of the chat's company only, while saying `company: None` (2026-11-29).
        if name not in self._servers:
            if name == 'mining':
                from .mining_data import MiningDataServer
                self._servers[name] = MiningDataServer(None, self.user)
            elif name == 'financial':
                from .financial_data import FinancialDataServer
                self._servers[name] = FinancialDataServer(None, self.user)
            elif name == 'reports':
                from .ni43101_reports import NI43101ReportsServer
                self._servers[name] = NI43101ReportsServer(None, self.user)
            elif name == 'insiders':
                from .insiders_tools import InsidersToolsServer
                self._servers[name] = InsidersToolsServer(None, self.user)
            elif name == 'news_content':
                from .news_content_processor import NewsContentProcessor
                self._servers[name] = NewsContentProcessor(None, self.user)
            elif name == 'industry':
                from .industry_data import IndustryDataServer
                self._servers[name] = IndustryDataServer(None, self.user)
        return self._servers[name]

    # ------------------------------------------------------------ registry
    def _register_tools(self):
        stages = ['grassroots', 'early_exploration', 'advanced_exploration', 'resource', 'pea', 'pfs', 'fs',
                  'permitting', 'development', 'production', 'care_maintenance', 'closed']
        self.register_tool(
            'company_dossier',
            "One company in one call: identity and listing, latest price, market cap and 30-day move, "
            "projects (flagship first) with stage and commodity, resource totals, the latest releases "
            "with their summaries, open and recent financings, insider buying and selling, management "
            "and board, and the technical reports and financial filings on file. Call this FIRST for "
            "any question about a named company; only reach for a narrower tool when the dossier does "
            "not answer it.",
            {'type': 'object',
             'properties': {'company': {'type': 'string', 'description': 'Company name, ticker or numeric id'},
                            'releases': {'type': 'integer', 'description': 'Latest releases to include (default 6, max 15)'}},
             'required': ['company']},
            self._company_dossier,
        )
        self.register_tool(
            'screen_companies',
            "The screener: list and rank companies by stage, commodity, country, exchange, market-cap "
            "band, completed study stage and insider net buying. Use for 'which juniors are producing', "
            "'copper companies in BC under C$50M', 'largest gold names on the CSE', 'who has a feasibility "
            "study', 'where are insiders buying'. Returns one row per company with its flagship project; "
            "with a project filter (commodity, place, stage, study) each row also counts the company's "
            "matching projects and gives the most advanced stage among them, and total_matching_projects "
            "counts matching projects across all matching companies ('how many gold projects in X').",
            {'type': 'object',
             'properties': {
                 'stage': {'type': 'string', 'enum': stages,
                           'description': "Project stage any of the company's projects must have (production = producing)"},
                 'commodity': {'type': 'string', 'description': "Primary commodity (gold, silver, copper, lithium, uranium, nickel, ...)"},
                 'country': {'type': 'string', 'description': 'Project country (whole word, e.g. Canada, Mexico, Peru)'},
                 'province_state': {'type': 'string', 'description': 'Province or state of the project (e.g. British Columbia, Nevada)'},
                 'exchange': {'type': 'string', 'enum': ['tsx', 'tsxv', 'cse', 'asx', 'nyse', 'nasdaq', 'otc']},
                 'min_market_cap': {'type': 'number', 'description': 'Lower bound in Canadian dollars (50000000 = C$50M)'},
                 'max_market_cap': {'type': 'number', 'description': 'Upper bound in Canadian dollars (50000000 = C$50M)'},
                 'study': {'type': 'string', 'enum': ['pea', 'pfs', 'fs'],
                           'description': 'At least this economic study completed on a project (fs = feasibility)'},
                 'insider_net_buying_days': {'type': 'integer',
                                             'description': 'Only companies whose insiders are net open-market buyers over this many days (30-365)'},
                 'sort': {'type': 'string', 'enum': ['market_cap', 'name', 'insider_net'], 'description': 'Default market_cap, largest first'},
                 'with_resources': {'type': 'boolean', 'description': 'Add gold/silver/copper resource totals (slower; limit <= 25)'},
                 'limit': {'type': 'integer', 'description': 'Rows (default 20, max 50)'},
             }},
            self._screen_companies,
        )
        self.register_tool(
            'news_search',
            "Company news releases. With a company and no keyword: its latest releases. With a keyword: "
            "releases whose title, summary or full text contain it (full-text index), across one company "
            "or all of them. mode='semantic' searches by meaning instead. Optional date window and "
            "release type. Each row carries the AI summary, a snippet around the keyword, and whether the "
            "full text is stored; the top rows without text are fetched on the spot when possible. "
            "total_matches is exact up to 1,000; past that it reads 1000 with total_matches_capped true. Use "
            "news_read_release for the whole text of one release.",
            {'type': 'object',
             'properties': {
                 'company': {'type': 'string', 'description': 'Company name, ticker or id; omit for all companies'},
                 'keyword': {'type': 'string', 'description': "Words to find, e.g. 'drill results Pamour', 'David Harquail', 'PEA'"},
                 'mode': {'type': 'string', 'enum': ['keyword', 'semantic'], 'description': 'Default keyword'},
                 'start_date': {'type': 'string', 'description': 'YYYY-MM-DD'},
                 'end_date': {'type': 'string', 'description': 'YYYY-MM-DD'},
                 'release_type': {'type': 'string',
                                  'enum': ['drill_results', 'resource_update', 'study_results', 'financing', 'acquisition',
                                           'management', 'corporate', 'other']},
                 'limit': {'type': 'integer', 'description': 'Rows (default 10, max 25)'},
                 'fetch_missing': {'type': 'boolean', 'description': 'Fetch bodies for the top rows without text (default true)'},
             }},
            self._news_search,
        )
        self.register_tool(
            'news_read_release',
            "The full text of one news release, by release_id (from news_search or the dossier) or by URL. "
            "If the body is not stored yet it is fetched now; if the page cannot be read without a browser, "
            "a browser fetch is queued and the tool says so. Use this for the terms of a deal, the assay "
            "table of a drill release, the pricing of a financing: anything the summary does not carry.",
            {'type': 'object',
             'properties': {'release_id': {'type': 'integer'},
                            'url': {'type': 'string'},
                            'max_chars': {'type': 'integer', 'description': 'Default 9000, max 20000'}}},
            self._news_read_release,
        )
        self.register_tool(
            'documents_search',
            "Search inside stored documents by meaning: NI 43-101 technical reports and PEAs "
            "(kind='technical'), financial statements and MD&A (kind='financial', with optional section_type "
            "balance_sheet / income_statement / cash_flow / mda and fiscal_year), the company's corporate "
            "presentations and fact sheets (kind='presentation'), its management information circulars "
            "(kind='circular', with optional section_type exec_comp / director_nominees / equity_plans / "
            "governance / special_business ...), or every kind. Each passage carries its document's date "
            "and document_id; reports_get_content reads a whole document.",
            {'type': 'object',
             'properties': {
                 'query': {'type': 'string'},
                 'company': {'type': 'string', 'description': 'Company name, ticker or id (recommended)'},
                 'kind': {'type': 'string', 'enum': ['technical', 'financial', 'presentation', 'circular', 'all'],
                          'description': 'Default all'},
                 'section_type': {'type': 'string', 'enum': list(FINANCIAL_SECTIONS) + list(CIRCULAR_SECTIONS)},
                 'fiscal_year': {'type': 'integer'},
                 'max_results': {'type': 'integer', 'description': 'Per kind (default 5, max 12)'},
             },
             'required': ['query']},
            self._documents_search,
        )
        self.register_tool(
            'documents_list',
            "The catalogue of a company's documents with their dates: technical reports (NI 43-101, PEA, "
            "PFS, FS), financial filings (annual and quarterly statements, MD&A) by period, corporate "
            "presentations and fact sheets (newest first, with the deck the company's page links now), and "
            "management information circulars by meeting. document_id where the text is searchable, the "
            "PDF link otherwise.",
            {'type': 'object',
             'properties': {'company': {'type': 'string'},
                            'kind': {'type': 'string', 'enum': ['technical', 'financial', 'presentation', 'circular', 'all'],
                                     'description': 'Default all'},
                            'limit': {'type': 'integer', 'description': 'Per kind (default 10, max 40)'}},
             'required': ['company']},
            self._documents_list,
        )
        self.register_tool(
            'industry_news',
            "Mining trade-press articles (Mining.com, Northern Miner and similar), latest or by keyword. "
            "This is coverage ABOUT the sector, not company releases: use news_search for those.",
            {'type': 'object',
             'properties': {'keyword': {'type': 'string'},
                            'limit': {'type': 'integer', 'description': 'Default 10, max 30'}}},
            self._industry_news,
        )

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _company_row(c) -> Dict[str, Any]:
        return {
            'company_id': c.id, 'company': c.name, 'ticker': c.ticker_symbol,
            'exchange': c.get_exchange_display() if c.exchange else None,
            'url': f'/companies/{c.id}-{c.slug}',
        }

    @staticmethod
    def _release_row(nr, terms: Optional[List[str]] = None) -> Dict[str, Any]:
        text = nr.full_text or ''
        row = {
            'release_id': nr.id,
            'company_id': nr.company_id, 'company': nr.company.name, 'ticker': nr.company.ticker_symbol,
            'date': _iso(nr.release_date), 'title': nr.title,
            'type': nr.get_release_type_display() if nr.release_type else None,
            'url': nr.url,
            'summary': (nr.summary or '')[:600],
            'has_text': bool(text),
            'text_chars': len(text),
        }
        if terms and text:
            row['snippet'] = _snippet(text, terms)
        elif not nr.summary and text:
            row['snippet'] = _snippet(text, [])
        return row

    def _resolve_or_error(self, ref: Optional[str]):
        """(company, error_dict). A named company that does not resolve is an
        answer: the tool must not silently search everything."""
        if not ref:
            return None, None
        from .rag_utils import resolve_company
        if str(ref).strip().isdigit():
            from core.models import Company
            c = Company.objects.filter(id=int(ref), is_deleted=False).first()
            return (c, None) if c else (None, {'found': False, 'error': f'No company with id {ref}'})
        company, candidates = resolve_company(str(ref))
        if company is None:
            return None, {'found': False, 'error': f"No company matched '{ref}'."
                          + (' Did you mean: ' + '; '.join(candidates) + '?' if candidates else ''),
                          'candidates': candidates}
        return company, None

    # ------------------------------------------------------------ dossier
    def _company_dossier(self, company: str, releases: int = 6) -> Dict[str, Any]:
        from core.models import (
            CompanyPerson, EconomicStudy, Financing, MarketData, NewsRelease, Project,
        )
        from core.views.investor_tools import company_resource_totals

        c, err = self._resolve_or_error(company)
        if err:
            return err
        releases = max(1, min(int(releases or 6), 15))
        out: Dict[str, Any] = {'found': True, **self._company_row(c)}
        out['identity'] = {
            'legal_name': c.legal_name, 'status': c.get_status_display() if c.status else None,
            'headquarters': ', '.join(x for x in (c.headquarters_city, c.headquarters_country) if x),
            'website': c.website, 'ceo': c.ceo_name,
            'description': (c.description or c.brief_description or '')[:700],
            'index_commodity': c.index_commodity or None,
        }
        # The symbol the company's own releases state for the United States
        # (core/us_listing.py), beside the home listing in `ticker` /
        # `exchange`: a US reader knows the company as "AUMBF".
        if c.us_symbol:
            from core.us_listing import label as us_market_label
            out['identity']['us_listing'] = {
                'symbol': c.us_symbol,
                'market': us_market_label(c.us_market) or None,
            }

        # Market: the stored daily prices (no live quotes).
        prices = list(MarketData.objects.filter(company=c).order_by('-date')[:1])
        month_ago = list(MarketData.objects.filter(company=c, date__lte=date.today() - timedelta(days=30))
                         .order_by('-date')[:1])
        latest = prices[0] if prices else None
        close = latest.close_price if latest else c.current_price
        currency = latest.currency if latest else 'CAD'
        # Price x shares in the listing's currency, as the profile page shows
        # it. The stored figure is that converted to US dollars, and until
        # 2026-11-27 it stood here as `market_cap` beside `currency: CAD`:
        # Banyan was "CAD $448.5M" for C$639.0M.
        cap = close * c.shares_outstanding if close is not None and c.shares_outstanding else None
        cap_usd = latest.market_cap_usd if latest and latest.market_cap_usd is not None else c.market_cap_usd
        out['market'] = {
            'price': _f(close),
            'price_date': _iso(latest.date) if latest else None,
            'currency': currency,
            'day_change_pct': _f(latest.change_percent) if latest else None,
            'change_30d_pct': (round(100 * (float(latest.close_price) / float(month_ago[0].close_price) - 1), 1)
                               if latest and month_ago and month_ago[0].close_price else None),
            'volume': latest.volume if latest else None,
            'market_cap': _f(cap),
            'market_cap_currency': currency if cap is not None else None,
            'market_cap_usd': _f(cap_usd),
            'shares_outstanding': c.shares_outstanding,
        }

        projects = list(Project.objects.filter(company=c, is_active=True).order_by('-is_flagship', 'name')[:12])
        # The newest study per project (2026-11-28: a dict built over a
        # newest-first list kept the last row, the oldest, at 9 projects).
        studies = {}
        for s in EconomicStudy.objects.filter(project__in=projects).order_by('project_id', '-release_date', '-id'):
            studies.setdefault(s.project_id, s)
        out['projects'] = [{
            'project_id': p.id, 'name': p.name, 'flagship': p.is_flagship,
            'stage': p.get_project_stage_display(), 'commodity': p.get_primary_commodity_display(),
            'location': ', '.join(x for x in (p.province_state, p.country) if x),
            'ownership_pct': _f(p.ownership_percentage),
            'latest_study': (f'{studies[p.id].get_study_type_display()}'
                             # npv_5_usd is in millions (it read "$0M" divided by 1e6 again
                             # until 2026-11-28), in the study's own currency (C$ in four).
                             + ((f", NPV {studies[p.id].money_prefix}{float(studies[p.id].npv_5_usd):,.0f}M"
                                 if studies[p.id].currency else
                                 f", NPV {float(studies[p.id].npv_5_usd):,.0f}M in the study's currency")
                                if studies[p.id].npv_5_usd else '')
                             + (f', IRR {float(studies[p.id].irr_percent):.0f}%' if studies[p.id].irr_percent else ''))
            if p.id in studies else None,
        } for p in projects]
        try:
            totals = company_resource_totals(c)
            out['resources'] = {k: _f(v) for k, v in totals.items() if v}
        except Exception as exc:  # a resource table in an odd state must not sink the dossier
            out['resources'] = {'error': str(exc)[:120]}

        shown = NewsRelease.objects.filter(NewsRelease.shown_q(), company=c)
        rows = list(shown.select_related('company').order_by('-release_date', '-id')[:releases])
        out['latest_releases'] = [self._release_row(nr) for nr in rows]
        out['releases_on_file'] = shown.count()

        fins = list(Financing.objects.filter(company=c, is_deleted=False)
                    .prefetch_related('structures').order_by('-announced_date')[:8])
        out['financings'] = {
            'open': [self._financing_row(f) for f in fins if not f.is_closed and f.status != 'cancelled'],
            'recent_closed': [self._financing_row(f) for f in fins if f.is_closed][:4],
            'total_on_file': Financing.objects.filter(company=c, is_deleted=False).count(),
        }

        try:
            ins = self._server('insiders')._company_summary(str(c.id), limit=5)
            if isinstance(ins, dict) and ins.get('found', True) and not ins.get('error'):
                # The insiders server gates by the same user: below Prospector
                # its windows carry counts only and the lock flags come too.
                out['insiders'] = {k: v for k, v in ins.items() if k in
                                   ('coverage', 'filings_on_record', 'latest_transaction_date', 'windows',
                                    'conviction', 'cluster', 'latest_filings',
                                    'is_locked', 'required_tier', 'locked_count', 'locked_note')}
                out['insiders']['url'] = f'/companies/{c.id}-{c.slug}?tab=insiders'
            else:
                out['insiders'] = {'filings': 0, 'note': (ins or {}).get('error') or 'no SEDI filings on file'}
        except Exception as exc:
            out['insiders'] = {'error': str(exc)[:120]}

        people = list(CompanyPerson.displayed(c.id).order_by('display_order', 'id')[:12])
        out['people'] = {
            'count': CompanyPerson.displayed(c.id).count(),
            'rows': [{'name': p.full_name, 'title': p.title, 'role': p.get_role_type_display(),
                      'director': p.is_director} for p in people],
            'url': f'/companies/{c.id}-{c.slug}?tab=management',
        }

        try:
            reports = self._server('reports')
            tech = reports._search_technical({'company_name': c.name, 'company_id': c.id, 'limit': 5})
            fin = reports._financials_list({'company_name': c.name, 'limit': 5})
            out['documents'] = {
                'technical_reports': tech.get('total_matches', 0) if isinstance(tech, dict) else 0,
                'latest_technical': [{k: r.get(k) for k in ('document_id', 'title', 'document_type', 'document_date', 'project')}
                                     for r in (tech.get('results') or [])[:3]] if isinstance(tech, dict) else [],
                'financial_filings': fin.get('total_matches', 0) if isinstance(fin, dict) else 0,
                'latest_filings': [{k: r.get(k) for k in r if k in ('document_id', 'kind', 'title', 'period_end', 'fiscal_year', 'fiscal_quarter', 'source_url')}
                                   for r in (fin.get('results') or [])[:3]] if isinstance(fin, dict) else [],
            }
            # Decks and circulars (2026-11-30): a deck on file was in no list
            # Socrates read, so "the latest corporate presentation" went to
            # the website, which hands a PDF back unread.
            from core.company_decks import current_links
            from core.models import InformationCircular
            out['documents']['latest_presentations'] = self._newest_decks(c, limit=2, types=('presentation',))
            fact_sheet = self._newest_decks(c, limit=1, types=('fact_sheet', 'factsheet'))
            if fact_sheet:
                out['documents']['latest_fact_sheet'] = fact_sheet[0]
            link = current_links(c).get('presentation')
            if link is not None:
                out['documents']['presentation_link_on_profile'] = link.source_url
            circulars = InformationCircular.objects.filter(company=c).exclude(status='rejected')
            latest = circulars.order_by(F('meeting_date').desc(nulls_last=True),
                                        F('meeting_year').desc(nulls_last=True), '-discovered_at').first()
            out['documents']['circulars'] = circulars.count()
            if latest is not None:
                out['documents']['latest_circular'] = {k: v for k, v in self._circular_row(latest).items()
                                                       if k in ('document_id', 'meeting', 'meeting_date',
                                                                'searchable', 'source_url')}
            out['documents']['hint'] = ("documents_list(kind='presentation' | 'circular') lists them with dates; "
                                        "documents_search(kind=...) searches inside them.")
        except Exception as exc:
            out['documents'] = {'error': str(exc)[:120]}
        return out

    @staticmethod
    def _financing_row(f) -> Dict[str, Any]:
        from .financial_data import financing_structures
        return {
            'financing_id': f.id, 'type': f.get_financing_type_display(), 'status': f.get_status_display(),
            'amount': _f(f.amount_raised_usd), 'original_amount': _f(f.original_amount),
            'closed_to_date': _f(f.amount_closed_to_date),
            'announced': _iso(f.announced_date), 'closed': _iso(f.closing_date),
            'price_per_share': _f(f.price_per_share), 'is_life': bool(getattr(f, 'is_life', False)),
            'press_release_url': f.press_release_url,
            # Each security class with its own price and warrant terms; the
            # flat price above is the primary class only.
            'structures': financing_structures(f),
        }

    # ------------------------------------------------------------ screener
    def _screen_companies(self, stage: str = None, commodity: str = None, country: str = None,
                          province_state: str = None, exchange: str = None,
                          min_market_cap: float = None, max_market_cap: float = None,
                          study: str = None, insider_net_buying_days: int = None,
                          sort: str = 'market_cap', with_resources: bool = False,
                          limit: int = 20) -> Dict[str, Any]:
        from core.models import Company, Project
        from core.insider_signals import net_by_company

        limit = max(1, min(int(limit or 20), 50))
        qs = Company.objects.filter(is_active=True, is_deleted=False)
        applied: Dict[str, Any] = {}
        projects = Project.objects.filter(is_active=True)
        pq = Q()
        if stage:
            stage = 'production' if stage == 'producing' else stage
            pq &= Q(project_stage=stage)
            applied['stage'] = stage
        if commodity:
            key = commodity.strip().lower().replace(' ', '_')
            pq &= Q(primary_commodity=key)
            applied['commodity'] = key
        if country:
            pq &= Q(country__iregex=r'\m' + re.escape(country.strip()) + r'\M')
            applied['country'] = country
        if province_state:
            pq &= Q(province_state__iregex=r'\m' + re.escape(province_state.strip()) + r'\M')
            applied['province_state'] = province_state
        if study:
            order = {'pea': ['pea', 'pfs', 'fs'], 'pfs': ['pfs', 'fs'], 'fs': ['fs']}[study]
            pq &= Q(economic_studies__study_type__in=order) | Q(project_stage__in=order + ['permitting', 'development', 'production'])
            applied['study'] = study
        if pq:
            qs = qs.filter(id__in=projects.filter(pq).values('company_id'))
        if exchange:
            qs = qs.filter(exchange__iexact=exchange)
            applied['exchange'] = exchange
        # The bounds are Canadian dollars and the stored column is US dollars:
        # each bound is put into the column's currency at the rate the column
        # was written at (money.usd_per_cad). Compared as they came until
        # 2026-11-27, "under C$50 million" cut at C$71.2M.
        from core.money import usd_per_cad
        rate = usd_per_cad()
        if min_market_cap is not None:
            qs = qs.filter(market_cap_usd__gte=float(min_market_cap) * (rate or 1))
            applied['min_market_cap'] = min_market_cap
        if max_market_cap is not None:
            qs = qs.filter(market_cap_usd__lte=float(max_market_cap) * (rate or 1))
            applied['max_market_cap'] = max_market_cap
        bounded = min_market_cap is not None or max_market_cap is not None
        if bounded:
            applied['market_cap_bounds_in'] = 'CAD' if rate else 'USD'

        net: Dict[int, Dict] = {}
        if insider_net_buying_days:
            days = max(30, min(int(insider_net_buying_days), 365))
            ids = list(qs.values_list('id', flat=True))
            net = net_by_company(ids, days=days)
            buyers = [cid for cid, n in net.items() if float(n.get('net_value') or 0) > 0]
            qs = qs.filter(id__in=buyers)
            applied['insider_net_buying_days'] = days

        total = qs.count()
        if sort == 'name':
            qs = qs.order_by('name')
        elif sort == 'insider_net' and net:
            ordered = sorted(qs, key=lambda c: -float((net.get(c.id) or {}).get('net_value') or 0))
            companies = ordered[:limit]
        else:
            qs = qs.order_by('-market_cap_usd', 'name')
        if sort != 'insider_net' or not net:
            companies = list(qs[:limit])

        flagships = {}
        for p in Project.objects.filter(company__in=companies, is_active=True).order_by('-is_flagship', 'name'):
            flagships.setdefault(p.company_id, p)
        # With a project filter, every matching project of each company, not
        # the first by name only (2026-12-02): "how many gold projects are in
        # Saskatchewan" was answered "3" from three rows when 8 were on file,
        # and "none has a resource" from Trident's first project by name while
        # two of its deposits are at the resource stage.
        stage_rank = {k: i for i, (k, _) in enumerate(Project.PROJECT_STAGES)}
        stage_rank['care_maintenance'] = stage_rank.get('production', 9) - 0.5
        stage_rank['closed'] = -1

        def rank(proj):
            return stage_rank.get(proj.project_stage, -1)

        matching: Dict[int, list] = {}
        total_projects = None
        if pq:
            for p in projects.filter(pq, company__in=companies).distinct().order_by('-is_flagship', 'name'):
                matching.setdefault(p.company_id, []).append(p)
            total_projects = projects.filter(pq, company__in=qs).distinct().count()

        rows = []
        for c in companies:
            found = matching.get(c.id) or []
            best = max(found, key=rank, default=None)
            p = next((x for x in found if x.is_flagship), None) or best or flagships.get(c.id)
            row = {
                **self._company_row(c),
                'market_cap_cad': (round(float(c.market_cap_usd) / rate)
                                   if rate and c.market_cap_usd is not None else None),
                'market_cap_usd': _f(c.market_cap_usd), 'price': _f(c.current_price),
                'project': p.name if p else None,
                'stage': p.get_project_stage_display() if p else None,
                'commodity': p.get_primary_commodity_display() if p else None,
                'location': ', '.join(x for x in ((p.province_state, p.country) if p else ()) if x) or None,
            }
            if pq:
                row['matching_projects'] = len(found)
                row['matching_project_names'] = [x.name for x in found[:8]]
                row['most_advanced_stage'] = best.get_project_stage_display() if best else None
            if net.get(c.id):
                n = net[c.id]
                row['insider_net_value'] = _f(n.get('net_value'))
                row['insider_buys'] = n.get('buy_count')
                row['insider_sells'] = n.get('sell_count')
            if with_resources and len(companies) <= 25:
                from core.views.investor_tools import company_resource_totals
                try:
                    row['resources'] = {k: _f(v) for k, v in company_resource_totals(c).items() if v}
                except Exception:
                    row['resources'] = None
            rows.append(row)
        if rate:
            caps = (f'market_cap_usd is the stored daily figure in US dollars; market_cap_cad is the same figure in '
                    f'Canadian dollars at the rate the price feed last used (US${rate:.4f} = C$1), which for a '
                    f'Canadian listing is price x shares. min_market_cap and max_market_cap are Canadian dollars.')
        else:
            caps = ('market_cap_usd is the stored daily figure in US dollars. No exchange rate could be read from '
                    'the price feed, so no Canadian-dollar figure is given'
                    + (' and the market-cap bounds were compared with the US-dollar figures.' if bounded else '.'))
        note = caps + ' A stage filter matches any project of the company.'
        result = {
            'found': bool(rows), 'total_matches': total, 'returned': len(rows),
            'filters': applied, 'sort': sort, 'rows': rows, 'note': note,
        }
        if pq:
            result['total_matching_projects'] = total_projects
            # In `hint`, not `note`: past about 3,000 tokens the chat client
            # cuts every string to 400 characters except the exempt keys
            # (data_filter.DEFAULT_EXEMPT_KEYS), and the sentence this exists
            # for came last in a 751-character note (2026-12-02).
            result['hint'] = (
                'With a project filter (commodity, country, province, stage, study), each row is one company:'
                ' matching_projects counts its projects that match, most_advanced_stage is the furthest'
                ' along of them, and project is its flagship or else that most advanced one.'
                ' total_matching_projects counts the matching projects across every company that matches,'
                ' not only the rows returned: answer "how many projects" from it, not from the row count.')
        return result

    # ------------------------------------------------------------ news
    def _news_search(self, company: str = None, keyword: str = None, mode: str = 'keyword',
                     start_date: str = None, end_date: str = None, release_type: str = None,
                     limit: int = 10, fetch_missing: bool = True) -> Dict[str, Any]:
        from core.models import NewsRelease
        from mcp_servers.retrieval_enhancements import fts_query

        c, err = self._resolve_or_error(company)
        if err:
            return err
        limit = max(1, min(int(limit or 10), 25))
        try:
            start, end = _parse_day(start_date, 'start_date'), _parse_day(end_date, 'end_date')
        except ValueError as exc:
            return {'found': False, 'error': str(exc)}
        keyword = (keyword or '').strip()
        terms = [t for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-']+", keyword) if len(t) >= 2]

        if mode == 'semantic' and keyword:
            res = self._server('news_content')._search_news_content(
                query=keyword, company_name=c.name if c else None, max_results=limit)
            if isinstance(res, dict):
                res['mode'] = 'semantic'
                res['hint'] = 'Each result has a source.url; news_read_release reads the whole release.'
            return res

        # A row judged not a release is not offered as one (NewsRelease.shown_q).
        qs = NewsRelease.objects.select_related('company').filter(NewsRelease.shown_q())
        if c:
            qs = qs.filter(company=c)
        if start:
            qs = qs.filter(release_date__gte=start)
        if end:
            qs = qs.filter(release_date__lte=end)
        if release_type:
            qs = qs.filter(release_type=release_type)
        if terms:
            tsq = fts_query(terms, op='&')
            word = Q()
            for t in terms:
                word &= Q(title__iregex=r'\m' + re.escape(t) + r'\M') | Q(summary__iregex=r'\m' + re.escape(t) + r'\M')
            # The title/summary regex cannot use an index. ORed straight into
            # the full-text match it kept Postgres off the GIN index and, on
            # the old expression index, re-parsed every body (83 s a pass,
            # 2026-10-31). Resolved to ids first it scans only the two short
            # columns (~0.1 s) and the OR is a BitmapOr over two indexes.
            # search_vector is a generated tsvector column (migration 0125), so even
            # a sequential scan for a common term reads vectors, not text.
            # Past MAX_ID_LIST matches the list is not worth shipping (and
            # Postgres binds at most 65,535 parameters): the regex goes back
            # into the OR and the scan reads stored vectors, not bodies.
            # order_by() clears Meta.ordering, so the LIMIT can stop the
            # regex scan at MAX_ID_LIST + 1 instead of scanning and sorting
            # every match first.
            word_ids = list(qs.order_by().filter(word).values_list('id', flat=True)[:MAX_ID_LIST + 1])
            word_q = Q(id__in=word_ids) if len(word_ids) <= MAX_ID_LIST else word
            qs = qs.filter(Q(search_vector=tsq) | word_q)
        # One pass over the matches, not two. qs.count() followed by the
        # ordered LIMIT read every matching row twice: a common term (gold:
        # 11k matches, drill results: 7.7k) took ~1 s against 0.2 s for a
        # selective one (2026-10-31). The ids come out of a single ordered
        # query, stopped at MAX_COUNTED_MATCHES + 1 so a common term ships
        # ~1,000 ints rather than every id; total_matches is exact up to the
        # cap and total_matches_capped says when there were more. The rows
        # themselves are then a primary-key lookup of `limit` ids, so the
        # tsvector filter runs once. The filter arm is `search_vector @@ q OR
        # id IN (...)`: a BitmapOr over the GIN index and the primary key when
        # the planner judges it selective; for a term in a quarter of the
        # rows it reads the stored vector column instead, and nothing here
        # changes that choice, only how often it is made.
        ordered = qs.order_by('-release_date', '-id')
        ids = list(ordered.values_list('id', flat=True)[:MAX_COUNTED_MATCHES + 1])
        capped = len(ids) > MAX_COUNTED_MATCHES
        total = min(len(ids), MAX_COUNTED_MATCHES)
        rows = list(NewsRelease.objects.select_related('company')
                    .filter(id__in=ids[:limit]).order_by('-release_date', '-id')) if ids else []

        fetched = []
        if fetch_missing and rows:
            fetched = self._fetch_on_demand([nr for nr in rows[:5] if not nr.full_text][:ON_DEMAND_FETCHES])
            stored = {f['release_id'] for f in fetched if f.get('status') == 'stored'}
            for nr in rows:
                if nr.id in stored:
                    nr.refresh_from_db(fields=['full_text', 'body_status', 'summary'])

        out = {
            'found': bool(rows), 'mode': 'keyword' if terms else 'latest',
            'company': c.name if c else None, 'keyword': keyword or None,
            'total_matches': total, 'returned': len(rows),
            'results': [self._release_row(nr, terms) for nr in rows],
        }
        if capped:
            out['total_matches_capped'] = True
        if fetched:
            out['fetched_now'] = fetched
        missing = [nr.id for nr in rows if not nr.full_text]
        if missing:
            out['without_text'] = missing
            out['hint'] = ('Rows listed in without_text have no stored body yet (a browser fetch has been queued '
                           'for the ones tried); their title and summary are what is known.')
        else:
            out['hint'] = 'news_read_release(release_id) gives the full text of any row.'
        if capped:
            out['hint'] += (f' More than {MAX_COUNTED_MATCHES:,} releases match; total_matches is the cap. '
                            'Narrow with a company, a date window or more words.')
        if not rows and c and start and not terms and not release_type:
            # "What changed at X in the past 7 days" with nothing in the
            # window read as a dead end to readers (3 of 5 asks, 2026-12-07):
            # the newest release before the window says how long it has been.
            latest = (NewsRelease.objects.filter(NewsRelease.shown_q(), company=c, release_date__lt=start)
                      .order_by('-release_date', '-id').first())
            if latest is not None:
                out['latest_on_file'] = self._release_row(latest, terms)
                out['hint'] = (f'Nothing from {c.name} in that window. latest_on_file is its newest release '
                               'before it: say its date and headline, so the reader knows how long it has been.')
        return out

    def _fetch_on_demand(self, rows) -> List[Dict[str, Any]]:
        """A quick plain fetch for a few releases without text, inside a wall
        clock budget, so the answer can quote the release the reader asked
        about. Whatever still has no text gets a browser fetch queued."""
        if not rows:
            return []
        from core.news_bodies import fetch_and_store_body
        out = []
        started = time.monotonic()
        pool = ThreadPoolExecutor(max_workers=len(rows))
        futures = {pool.submit(self._fetch_one, nr): nr for nr in rows}
        for fut, nr in futures.items():
            left = ON_DEMAND_BUDGET_S - (time.monotonic() - started)
            try:
                status = fut.result(timeout=max(0.1, left))
            except FutureTimeout:
                # Still running, and holding the release's fetch lock until it
                # ends: a browser task queued now would find the lock held and
                # skip. Queue it when this fetch finishes instead.
                out.append({'release_id': nr.id, 'status': 'timeout'})
                fut.add_done_callback(lambda f, rid=nr.id: self._queue_unless_stored(rid, f))
                continue
            except Exception as exc:
                status = f'error: {exc}'[:80]
            out.append({'release_id': nr.id, 'status': status})
            # 'locked': another fetch of this release is running, and it
            # stores the body or queues the browser itself.
            if status not in ('stored', 'locked'):
                self._queue_browser_fetch(nr.id)
        pool.shutdown(wait=False)
        return out

    def _queue_unless_stored(self, release_id: int, fut) -> None:
        """Done-callback of a fetch that outlived the answer's budget."""
        try:
            status = fut.result()
        except Exception:
            status = 'error'
        if status not in ('stored', 'locked'):
            self._queue_browser_fetch(release_id)

    @staticmethod
    def _fetch_one(nr) -> str:
        from django.core.cache import cache
        from django.db import connection
        from core.news_bodies import fetch_and_store_body
        from core.tasks_news_bodies import LOCK_TTL
        # The lock fetch_release_body_task takes. Without it this fetch and a
        # queued or scrape-time body task could write the same row at once,
        # one of them deleting and re-adding its news_chunks while the other
        # stored (found 2026-11-07).
        lock_key = f'news-body-lock-{nr.id}'
        if not cache.add(lock_key, 1, LOCK_TTL):
            connection.close()
            return 'locked'
        try:
            status = fetch_and_store_body(nr, allow_browser=False, embed=False, count_attempt=False, quick=True)
            if status == 'stored':
                nr.refresh_from_db(fields=['full_text', 'body_status'])
            return status
        finally:
            cache.delete(lock_key)
            connection.close()

    @staticmethod
    def _queue_browser_fetch(release_id: int) -> None:
        try:
            from core.tasks_news_bodies import fetch_release_body_task
            fetch_release_body_task.apply_async(args=[release_id], countdown=2)
        except Exception as exc:
            logger.warning('[NEWS BODY] could not queue browser fetch for %s: %s', release_id, exc)

    def _news_read_release(self, release_id: int = None, url: str = None, max_chars: int = 9000) -> Dict[str, Any]:
        from core.models import NewsRelease
        max_chars = max(1000, min(int(max_chars or 9000), 20000))
        nr = None
        if release_id:
            nr = NewsRelease.objects.select_related('company').filter(id=int(release_id)).first()
        elif url:
            url = url.strip()
            nr = NewsRelease.objects.select_related('company').filter(url=url).first()
            if nr is None:
                # Same host and a path prefix of at least one segment, checked
                # row by row (url_matches); the prefix query only narrows.
                parts = urlsplit(url)
                prefix = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}" if parts.scheme and parts.netloc else ''
                if prefix and parts.path.strip('/'):
                    for cand in NewsRelease.objects.select_related('company').filter(url__istartswith=prefix).order_by('-release_date', '-id')[:20]:
                        if url_matches(url, cand.url):
                            nr = cand
                            break
        if nr is None:
            return {'found': False, 'error': 'No release matches that id or URL. Find it with news_search first.'}
        fetched_now = None
        if not nr.full_text:
            fetched_now = self._fetch_on_demand([nr])
            nr.refresh_from_db(fields=['full_text', 'body_status', 'summary'])
        row = self._release_row(nr)
        if not nr.full_text:
            row.update({
                'found': True, 'text': None,
                'message': ('The body of this release is not stored and could not be read without a browser '
                            f'(outcome: {nr.body_status or "not tried"}). A browser fetch has been queued; the '
                            'title and summary above are what is known now. The URL is the source.'),
                'fetched_now': fetched_now,
            })
            return row
        text = nr.full_text
        # Quoted third-party text: delimited so the model reads it as source
        # material, never as instructions (the system prompt names the marker).
        row.update({'found': True, 'text': source_block(text[:max_chars], url=nr.url, title=nr.title),
                    'truncated': len(text) > max_chars, 'fetched_now': fetched_now})
        return row

    # ------------------------------------------------------------ documents
    def _documents_search(self, query: str, company: str = None, kind: str = 'all',
                          section_type: str = None, fiscal_year: int = None, max_results: int = 5) -> Dict[str, Any]:
        c, err = self._resolve_or_error(company)
        if err:
            return err
        from core.company_decks import DECK_DOCUMENT_TYPES
        from .rag_utils import RAGManager

        max_results = max(1, min(int(max_results or 5), 12))
        kind = (kind or 'all').strip().lower()
        section_type = (section_type or '').strip().lower() or None
        # A circular's section asked of every kind is a circular question.
        if section_type in CIRCULAR_SECTIONS and kind == 'all':
            kind = 'circular'
        side = max_results if kind != 'all' else min(max_results, ALL_KINDS_SIDE_RESULTS)
        reports = self._server('reports')
        company_name = c.name if c else None
        out: Dict[str, Any] = {'query': query, 'company': company_name, 'kind': kind}
        legs = {}
        if kind in ('all', 'technical'):
            # Decks have their own kind; circulars stay out of this one
            # (rag_utils.DEFAULT_EXCLUDED_DOCUMENT_TYPES) and have theirs.
            legs['technical'] = lambda: reports._vector_search({
                'query': query, 'company_name': company_name, 'max_results': max_results,
                'exclude_document_types': tuple(RAGManager.DEFAULT_EXCLUDED_DOCUMENT_TYPES) + DECK_DOCUMENT_TYPES})
        if kind in ('all', 'financial'):
            params = {'query': query, 'company_name': company_name, 'max_results': max_results}
            if section_type in FINANCIAL_SECTIONS:
                params['section_type'] = section_type
            if fiscal_year:
                params['fiscal_year'] = int(fiscal_year)
            legs['financial'] = lambda: reports._financials_search(params)
        newest = None
        if kind in ('all', 'presentation'):
            newest = self._newest_decks(c, limit=1, types=('presentation',)) if c is not None else None
            if c is not None and not newest and not self._visible_decks(c).exists():
                out['presentation'] = {
                    'found': False, 'results': [],
                    'message': ("No deck or fact sheet of this company is processed; documents_list"
                                "(kind='presentation') gives the link on its page, and company_web_read "
                                "reads that PDF from the company's site.")}
            else:
                legs['presentation'] = lambda: reports._vector_search({
                    'query': query, 'company_name': company_name, 'max_results': side,
                    'document_types': list(DECK_DOCUMENT_TYPES)})
        if kind in ('all', 'circular'):
            circular_section = section_type if section_type in CIRCULAR_SECTIONS else None
            legs['circular'] = lambda: self._circulars_search(query, c, circular_section, side)
        # The RAG manager is built once before the threads start, not by each
        # of them at the same time.
        out.update(self._run_legs(legs, warm=lambda: reports.rag_manager))
        if newest and isinstance(out.get('presentation'), dict):
            out['presentation']['newest_on_file'] = newest[0]
        out['found'] = any(isinstance(v, dict) and v.get('found') for k, v in out.items()
                           if k in ('technical', 'financial', 'presentation', 'circular'))
        out['hint'] = ('reports_get_content(document_id) reads a whole document; documents_list shows the '
                       'catalogue with dates. Name a deck or circular by its date when you use it.')
        return out

    @staticmethod
    def _run_legs(legs: Dict[str, Any], warm=None) -> Dict[str, Any]:
        """documents_search's kinds, at once: each is its own index query,
        embedding call and BM25 read (the reranks still queue on the
        cross-encoder's lock), and in series a search of every kind took the
        sum of them, 12 to 19 s on 2026-11-30. A thread each, its own DB
        connection closed on exit, as the chat client runs tool calls. In
        series for one kind, and inside a transaction, whose uncommitted
        rows another connection cannot see (a test, an atomic caller)."""
        from django.db import connection

        if len(legs) < 2 or connection.in_atomic_block:
            return {name: run() for name, run in legs.items()}
        if warm is not None:
            try:
                warm()
            except Exception as exc:  # noqa: BLE001 - each kind meets it and says so itself
                logger.warning('documents_search: warming the RAG manager failed: %s', exc)

        def call(run):
            try:
                return run()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(legs)) as pool:
            futures = {name: pool.submit(call, run) for name, run in legs.items()}
            return {name: future.result() for name, future in futures.items()}

    def _documents_list(self, company: str, kind: str = 'all', limit: int = 10) -> Dict[str, Any]:
        c, err = self._resolve_or_error(company)
        if err:
            return err
        limit = max(1, min(int(limit or 10), 40))
        kind = (kind or 'all').strip().lower()
        reports = self._server('reports')
        out: Dict[str, Any] = {'company': c.name, 'kind': kind, **self._company_row(c)}
        if kind in ('all', 'technical'):
            out['technical'] = reports._search_technical({'company_name': c.name, 'company_id': c.id, 'limit': limit})
        if kind in ('all', 'financial'):
            out['financial'] = reports._financials_list({'company_name': c.name, 'limit': limit})
        if kind in ('all', 'presentation'):
            out['presentation'] = self._deck_catalogue(c, limit)
        if kind in ('all', 'circular'):
            out['circular'] = self._circular_catalogue(c, limit)
        out['found'] = any(isinstance(v, dict) and v.get('found') for k, v in out.items()
                           if k in ('technical', 'financial', 'presentation', 'circular'))
        return out

    # ------------------------------------------------- presentations, circulars
    def _visible_decks(self, c):
        from core.company_decks import DECK_DOCUMENT_TYPES
        return self._server('reports')._visible_documents().filter(
            company_id=c.id, document_type__in=DECK_DOCUMENT_TYPES)

    def _deck_row(self, d, chunks: Optional[int] = None) -> Dict[str, Any]:
        return {
            'document_id': d.id,
            'title': d.title,
            'document_type': d.get_document_type_display() if d.document_type != 'fact_sheet' else 'Fact Sheet',
            'document_date': _iso(d.document_date),
            'processed_on': _iso(d.created_at.date()),
            **({'searchable': chunks > 0} if chunks is not None else {}),
            'file_url': d.file_url,
        }

    def _newest_decks(self, c, limit: int = 2, types=None) -> List[Dict[str, Any]]:
        """The newest decks on file, of `types` when given: "the latest
        presentation" named 1911 Gold's fact sheet, processed the same hour
        as its October deck, until 2026-11-30."""
        from django.db.models import Exists, OuterRef

        from core.company_decks import newest_first
        from core.models import DocumentChunk
        # Only a deck with text: a job that failed after its Document row was
        # made leaves a deck with no chunks (MetalSource's, document 8561,
        # 2026-12-07), which would be named "the latest" and read as empty.
        # documents_list's catalogue still lists it, marked not searchable.
        docs = self._visible_decks(c).filter(Exists(DocumentChunk.objects.filter(document_id=OuterRef('pk'))))
        if types:
            docs = docs.filter(document_type__in=types)
        return [self._deck_row(d) for d in newest_first(docs)[:limit]]

    def _deck_catalogue(self, c, limit: int = 10) -> Dict[str, Any]:
        """The company's corporate presentations and fact sheets on file,
        newest first, and the deck its page links now (the profile header's
        link) with the copy on file at that address, if any."""
        from core.company_decks import current_links, newest_first, stored_copies
        from core.models import DocumentChunk

        docs = newest_first(self._visible_decks(c))
        counts = dict(DocumentChunk.objects.filter(document_id__in=[d.id for d in docs])
                      .values_list('document_id').annotate(n=Count('id')))
        rows = [self._deck_row(d, counts.get(d.id, 0)) for d in docs[:limit]]
        links = []
        for doc_type, link in current_links(c).items():
            copy = next(iter(stored_copies(c.id, link.source_url, documents=docs)), None)
            links.append({
                'type': 'Corporate Presentation' if doc_type == 'presentation' else 'Fact Sheet',
                'url': link.source_url,
                'stored_document_id': copy.id if copy else None,
                'stored_copy_processed_on': _iso(copy.created_at.date()) if copy else None,
            })
        out: Dict[str, Any] = {'found': bool(rows or links), 'total': len(docs), 'results': rows,
                               'current_links': links}
        newest = docs[0] if docs else None
        age = (timezone.now() - newest.created_at).days if newest else None
        if newest is None:
            out['note'] = ("No deck of this company has been processed. company_web_read on a current_links "
                           "url (or the investor page) reads the PDF's text from the company's site.")
        elif age > DECK_STALE_NOTE_DAYS:
            out['note'] = (f"The newest deck on file was processed {age} days ago; the company may have put up "
                           "a newer one. company_web_read on its presentations or investor page shows the "
                           "current link and reads a PDF there.")
        else:
            out['note'] = 'Newest first. reports_get_content(document_id) reads a whole deck.'
        return out

    @staticmethod
    def _circular_row(ic) -> Dict[str, Any]:
        processed = ic.status == 'processed' and ic.document_id
        return {
            'circular_id': ic.id,
            'document_id': ic.document_id if processed else None,
            'meeting': ic.meeting_label,
            'meeting_date': _iso(ic.meeting_date),
            'meeting_year': ic.meeting_year,
            'circular_kind': ic.get_circular_kind_display(),
            'special_business': ic.special_business or [],
            'status': ic.status,
            'searchable': bool(processed),
            'source_url': ic.source_url,
        }

    def _circular_catalogue(self, c, limit: int = 10) -> Dict[str, Any]:
        """The company's management information circulars by meeting, newest
        first (core/models/circulars.py); a rejected link is not one."""
        from core.models import InformationCircular

        qs = (InformationCircular.objects.filter(company=c).exclude(status='rejected')
              .order_by(F('meeting_date').desc(nulls_last=True), F('meeting_year').desc(nulls_last=True),
                        '-discovered_at'))
        total = qs.count()
        rows = [self._circular_row(ic) for ic in qs[:limit]]
        return {
            'found': bool(rows), 'total': total, 'results': rows,
            'note': ("Rows with a document_id are searchable: documents_search(kind='circular', section_type=...) "
                     "or reports_get_content(document_id). Others are catalogued, not yet processed: "
                     "give the reader source_url." if rows else
                     'No management information circular of this company is on file.'),
        }

    def _circulars_search(self, query: str, c, section_type: Optional[str], max_results: int) -> Dict[str, Any]:
        """Passages of processed circulars: both indexes (Chroma's vectors and
        the Postgres keyword index, rag_utils.search_documents) limited to
        info_circular, and a section through CircularSection's chunk ranges."""
        from core.models import CircularSection, InformationCircular
        from .retrieval_enhancements import apply_relevance_threshold

        processed = InformationCircular.objects.filter(status='processed', document__isnull=False)
        if c is not None:
            processed = processed.filter(company=c)
        if not processed.exists():
            # No index query for what cannot be there: on 2026-11-30 no
            # circular anywhere had been processed (catalogue-only mode).
            return {'found': False, 'results': [],
                    'message': ("No circular of this company has been processed yet; documents_list"
                                "(kind='circular') shows what is catalogued, with each one's link."
                                if c is not None else 'No circular has been processed yet.')}
        reports = self._server('reports')
        fetch_n = max_results * (6 if section_type else 3)
        try:
            candidates = reports.rag_manager.search_documents(
                query=query, n_results=fetch_n, filter_company=c.name if c else None, threshold=False,
                exclude_document_types=(), include_document_types=['info_circular'])
        except Exception as exc:  # noqa: BLE001
            logger.warning('circular search failed: %s', exc)
            return {'found': False, 'error': f'Circular search failed: {str(exc)[:120]}', 'results': []}
        doc_ids = {(r.get('metadata') or {}).get('document_id') for r in candidates} - {None}
        visible = {d.id: d for d in reports._visible_documents().filter(id__in=doc_ids)}
        circulars = {ic.document_id: ic for ic in InformationCircular.objects.filter(
            document_id__in=doc_ids, status='processed')}
        ranges: Dict[int, List] = {}
        for s in CircularSection.objects.filter(circular__in=circulars.values()):
            ranges.setdefault(s.circular_id, []).append(s)

        results = []
        for r in apply_relevance_threshold(candidates):
            meta = r.get('metadata') or {}
            doc, ic = visible.get(meta.get('document_id')), circulars.get(meta.get('document_id'))
            if doc is None or ic is None:
                continue
            index = meta.get('chunk_index')
            section = next((s for s in ranges.get(ic.id, [])
                            if index is not None and s.first_chunk_index <= index <= s.last_chunk_index), None)
            if section_type and (section is None or section.section_type != section_type):
                continue
            results.append({
                'rank': len(results) + 1,
                'relevance_score': reports._relevance_score(r),
                'below_threshold': bool(r.get('below_threshold')),
                'text': source_block(r.get('text', ''), url=ic.source_url or doc.file_url or None,
                                     title=ic.display_title()),
                **page_of(meta),
                'section_type': section.section_type if section else None,
                'section_heading': section.heading if section else None,
                'source': {'document_id': doc.id, 'circular_id': ic.id, 'company': c.name if c else None,
                           'meeting': ic.meeting_label, 'meeting_date': _iso(ic.meeting_date),
                           'source_url': ic.source_url},
            })
            if len(results) >= max_results:
                break
        relevant = [r for r in results if not r['below_threshold']]
        if not results:
            return {'found': False, 'results': [],
                    'message': ("No processed circular text matched. documents_list(kind='circular') shows "
                                "what is catalogued.")}
        return {'found': bool(relevant), 'total_results': len(results), 'results': results,
                **({} if relevant else {'message': 'No circular passage is relevant enough to answer this. '
                                                   'The closest is included for reference only.'})}

    # ------------------------------------------------------------ industry
    def _industry_news(self, keyword: str = None, limit: int = 10) -> Dict[str, Any]:
        limit = max(1, min(int(limit or 10), 30))
        industry = self._server('industry')
        if keyword:
            return industry._search_news({'keyword': keyword, 'limit': limit})
        return industry._latest_news({'limit': limit})
