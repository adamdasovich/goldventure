"""
Investor Tools API endpoints.
Provides data for grade ranking, peer comparison, financing flow, and sector pulse.
"""
import hashlib
import json
import logging
import statistics
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Sum, Count, Avg, Q, F, Max, Min
from django.db.models.functions import TruncMonth, TruncWeek
from django.utils import timezone

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from ..entitlements import tier_gated
from .query_params import decimal_param, int_list_param, int_param

from ..models import (
    Company, Project, ResourceEstimate, EconomicStudy,
    Financing, MarketData, StockPrice, MetalPrice,
    NewsRelease, NewsArticle, PropertyListing,
)

logger = logging.getLogger(__name__)


def _tool_cache_key(prefix, **params):
    """Cache key from the parameters a tool actually reads, normalised.

    2026-10-24: every tool keyed its cache on ``request.GET.urlencode()``, so
    ``?days=90&x=1``, ``?days=90&x=2`` ... each missed and recomputed the
    whole payload — an unbounded set of keys any visitor could fill. The
    key is hashed so a free-text value (a due-diligence question) is safe
    for memcached-style key rules.
    """
    blob = json.dumps(params, sort_keys=True, default=str)
    return f"{prefix}:{hashlib.md5(blob.encode('utf-8')).hexdigest()}"


def _clean_doc_title(title):
    """
    Strip scraped URL query-string cruft (e.g. '?v=011202', '?2kjnty') that
    some Document titles carry, for cleaner display. Document titles never
    legitimately contain a '?', so everything from the first one is dropped.
    """
    if not title or '?' not in title:
        return title
    return title.split('?', 1)[0].strip()


# ============================================================================
# RESOURCE GRADE RANKER
# ============================================================================

# Resource categories, per CIM definitions as used by NI 43-101.
#
# These do NOT simply add up, which is what made the old Sum() over every row
# wrong. Measured and Indicated are often restated as a single combined "M&I"
# row, so a report carrying all three has the same tonnes twice. Reserves
# (Proven/Probable) are the economically mineable part of Measured/Indicated —
# a subset, never an addition. And CIM forbids adding Inferred to M&I at all,
# because Inferred has too little geological confidence to be treated as
# equivalent, so it is carried separately rather than folded into the total.
MEASURED_INDICATED = ('measured', 'indicated')
COMBINED_MI = 'mni'
INFERRED = 'inferred'
RESERVES = ('proven', 'probable')

GRAMS_PER_TROY_OZ = 31.1035


def summarize_resources(resources, commodity, include_inferred=True):
    """Collapse one project's estimates into a category-aware summary.

    `resources` must already be narrowed to a single report vintage.
    Returns None when the rows carry nothing usable for this commodity.

    `include_inferred=False` is the Grade Ranker's "Without the Inferred"
    (2026-12-04): grade, tonnes and contained metal from the Measured and
    Indicated rows alone, and None for a project that has none. The Inferred
    ounces are still reported beside them (`inferred_oz`), as left out.
    """
    def bucket(rows):
        tonnes = sum(float(r.tonnes or 0) for r in rows)
        gold = sum(float(r.gold_ounces or 0) for r in rows)
        silver = sum(float(r.silver_ounces or 0) for r in rows)
        return tonnes, gold, silver

    by_cat = {}
    for r in resources:
        by_cat.setdefault((r.category or '').lower(), []).append(r)

    # Prefer the combined M&I row when the report provides one; falling back to
    # separate Measured + Indicated only when it does not.
    if by_cat.get(COMBINED_MI):
        mi_rows = by_cat[COMBINED_MI]
    else:
        mi_rows = [r for c in MEASURED_INDICATED for r in by_cat.get(c, [])]

    inferred_rows = by_cat.get(INFERRED, [])
    reserve_rows = [r for c in RESERVES for r in by_cat.get(c, [])]

    mi_t, mi_au, mi_ag = bucket(mi_rows)
    inf_t, inf_au, inf_ag = bucket(inferred_rows)
    _, res_au, _ = bucket(reserve_rows)

    # Headline totals are M&I + Inferred, reported separately in the payload so
    # the split stays visible. Reserves are deliberately excluded from the
    # total to avoid counting the same ore twice.
    if include_inferred:
        tonnes = mi_t + inf_t
        gold_oz = mi_au + inf_au
        silver_oz = mi_ag + inf_ag
        counted = mi_rows + inferred_rows
    else:
        tonnes, gold_oz, silver_oz = mi_t, mi_au, mi_ag
        counted = list(mi_rows)
    if not counted:
        return None

    derived = []

    def weighted(field, ounces_field=None):
        """Tonnage-weighted grade. A plain Avg let a 140kt row outrank a 5Mt one.

        A row with contained ounces and tonnes and no stated grade is read
        at the grade those two figures imply (ounces x 31.1035 / tonnes):
        Silver X's and Bunker Hill's silver rows carry ounces and no grade,
        and ranked at 0.0 for want of one (2026-12-06).
        """
        num = den = 0.0
        for r in counted:
            g, t = getattr(r, field, None), float(r.tonnes or 0)
            if not g and ounces_field and t:
                oz = getattr(r, ounces_field, None)
                if oz:
                    g = float(oz) * GRAMS_PER_TROY_OZ / t
                    derived.append(r)
            if g and t:
                num += float(g) * t
                den += t
        return (num / den) if den else 0.0

    if commodity == 'silver':
        grade, ounces, unit = weighted('silver_grade_gpt', 'silver_ounces'), silver_oz, 'g/t Ag'
    elif commodity == 'copper':
        grade, ounces, unit = weighted('copper_grade_pct'), tonnes, '% Cu'
    else:
        grade, ounces, unit = weighted('gold_grade_gpt', 'gold_ounces'), gold_oz, 'g/t Au'

    if not grade and not ounces:
        return None

    dates = [r.report_date for r in counted if r.report_date]
    return {
        'grade': grade,
        'ounces': ounces,
        'tonnes': tonnes,
        'gold_oz': gold_oz,
        'silver_oz': silver_oz,
        'mi_oz': mi_au if commodity != 'silver' else mi_ag,
        'inferred_oz': inf_au if commodity != 'silver' else inf_ag,
        'reserve_oz': res_au,
        'grade_unit': unit,
        'grade_derived': bool(derived),
        'categories': sorted({(r.category or '').lower() for r in counted}),
        'report_date': max(dates) if dates else None,
        # The cut-off of each estimate counted, as the report states it. No
        # unit is stored: a grade of the metal or its equivalent, or a dollar
        # value a tonne. A project with an open pit and an underground
        # estimate carries two.
        'cutoffs': sorted({float(r.cutoff_grade) for r in counted if r.cutoff_grade is not None}),
    }


def company_resource_totals(company):
    """Category- and vintage-aware resource totals for one company.

    Sums the newest report vintage of each active project through
    summarize_resources(). A raw Sum() over every ResourceEstimate row counted
    combined-M&I rows on top of their Measured/Indicated components, reserves
    on top of the resources they are carved from, and every historical vintage
    on top of the current one — overstating restated companies severalfold.
    """
    totals = {'gold_oz': 0.0, 'silver_oz': 0.0, 'tonnes': 0.0}
    grade_num = grade_den = 0.0
    for project in Project.objects.filter(company=company, is_active=True):
        resources = list(ResourceEstimate.objects.filter(project=project))
        if not resources:
            continue
        dated = [r for r in resources if r.report_date]
        if dated:
            newest = max(r.report_date for r in dated)
            resources = [r for r in dated if r.report_date == newest]
        summary = summarize_resources(resources, 'gold')
        if summary is None:
            continue
        totals['gold_oz'] += summary['gold_oz']
        totals['silver_oz'] += summary['silver_oz']
        totals['tonnes'] += summary['tonnes']
        if summary['grade'] and summary['tonnes']:
            grade_num += summary['grade'] * summary['tonnes']
            grade_den += summary['tonnes']
    totals['avg_grade'] = (grade_num / grade_den) if grade_den else None
    return totals



# The Grade Ranker's "Without the Inferred" (the "Socrates Personality Layer"
# doc, section 6; 2026-12-04). The label on the saved view and the page.
MI_ONLY_LABEL = 'Measured and Indicated only'
MI_ONLY_TOOLTIP = (
    'Ranks on Measured and Indicated only: the categories drilled closely '
    'enough to support a mine plan.'
)
CUTOFF_NOTE = (
    "Cut-off: the figure each estimate states, in the report's own unit (a "
    "grade of the metal or its equivalent, or a dollar value a tonne). The "
    "unit is not stored, so read it in the report. A project whose estimates "
    "carry more than one shows each."
)


def _cutoff_text(cutoffs):
    """'0.5' or '0.5 / 2.5': the figures alone, trailing zeros dropped."""
    return ' / '.join(f'{c:.3f}'.rstrip('0').rstrip('.') for c in cutoffs)


def _companies_all_inferred(company_ids):
    """The companies, of those given, whose every estimate on file is
    Inferred: each active project's newest estimate holds Inferred rows and
    nothing else (no Measured, Indicated or combined row, and no reserve)."""
    if not company_ids:
        return set()
    by_project = {}
    for company_id, project_id, category, report_date in ResourceEstimate.objects.filter(
        project__company_id__in=company_ids, project__is_active=True,
    ).values_list('project__company_id', 'project_id', 'category', 'report_date'):
        by_project.setdefault((company_id, project_id), []).append(
            ((category or '').lower(), report_date))
    categories = {}
    for (company_id, _project_id), rows in by_project.items():
        dated = [d for _c, d in rows if d]
        if dated:
            newest = max(dated)
            rows = [(c, d) for c, d in rows if d == newest]
        categories.setdefault(company_id, set()).update(c for c, _d in rows)
    return {cid for cid, cats in categories.items() if cats == {INFERRED}}


def left_the_list(commodity, min_ounces, no_mi, below_minimum):
    """What "Without the Inferred" took off the list, counted, as fixed
    sentences. `no_mi`: rows with no Measured or Indicated figure;
    `below_minimum`: rows whose Measured and Indicated alone fall under the
    reader's minimum. The first sentence is the doc's, and is said only of a
    company whose every estimate on file is Inferred; a project that left
    while its company reports Measured, Indicated or reserves somewhere is
    counted in the second."""
    unit = 'tonne' if commodity == 'copper' else 'ounce'
    all_inferred = _companies_all_inferred({r['company_id'] for r in no_mi})
    companies = len(all_inferred)
    other = sum(1 for r in no_mi if r['company_id'] not in all_inferred)
    lines = []
    if companies == 1:
        lines.append(f'1 company left the list: every {unit} it reports is Inferred.')
    elif companies:
        lines.append(f'{companies} companies left the list: every {unit} they report is Inferred.')
    if other:
        subject = (
            ('1 other project' if companies else '1 project') if other == 1
            else (f'{other} other projects' if companies else f'{other} projects')
        )
        lines.append(
            f'{subject} left it: no Measured or Indicated {unit}s on file for '
            f'{"it" if other == 1 else "them"}.'
        )
    if below_minimum:
        count = len(below_minimum)
        lines.append(
            f'{count} more {"falls" if count == 1 else "fall"} under the minimum of '
            f'{min_ounces:,.0f} {unit}s once the Inferred is left out.'
        )
    return {
        'rows': len(no_mi) + len(below_minimum),
        'companies_all_inferred': companies,
        'other_projects': other,
        'below_minimum': len(below_minimum),
        'lines': lines,
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def grade_ranker(request):
    """
    Rank companies by resource grade and size.
    GET /api/tools/grade-ranker/?commodity=gold&sort=grade&min_ounces=0&stage=&basis=

    `basis=mi` is "Without the Inferred": every figure from the Measured and
    Indicated rows alone, each row's place against the full list
    (`rank_all`, `rank_change`), and `left`, what the list lost.
    """
    commodity = request.GET.get('commodity', 'gold').strip()
    sort_by = request.GET.get('sort', 'grade').strip()
    try:
        min_ounces = float(request.GET.get('min_ounces', 0))
    except (ValueError, TypeError):
        return Response({'error': 'min_ounces must be a number'}, status=400)
    stage_filter = request.GET.get('stage', '').strip()
    mi_only = request.GET.get('basis', '').strip().lower() == 'mi'

    cached_key = _tool_cache_key(
        'grade_ranker', commodity=commodity, sort=sort_by,
        min_ounces=min_ounces, stage=stage_filter, basis='mi' if mi_only else 'all',
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    projects_qs = Project.objects.filter(
        is_active=True,
        company__is_active=True,
    ).select_related('company').prefetch_related('resources')

    if commodity:
        projects_qs = projects_qs.filter(primary_commodity=commodity)
    if stage_filter:
        projects_qs = projects_qs.filter(project_stage=stage_filter)

    projects = list(projects_qs)
    project_ids = [p.id for p in projects]
    company_ids = {p.company_id for p in projects}

    # 2026-10-24: three queries for the whole table instead of three per
    # project (resources, newest economic study, latest close) — ~1,300
    # queries on a cold cache for ~430 projects. The newest study per
    # project and the latest close per company are picked from one ordered
    # query each.
    econ_by_project = {}
    for econ in EconomicStudy.objects.filter(
        project_id__in=project_ids
    ).order_by('project_id', '-release_date'):
        econ_by_project.setdefault(econ.project_id, econ)
    # A study recorded in C$ is converted for the US$ column (2026-11-29).
    from core.money import usd_per_cad
    cad_rate = usd_per_cad() if any(e.currency == 'CAD' for e in econ_by_project.values()) else None
    price_by_company = {}
    for price in StockPrice.objects.filter(
        company_id__in=company_ids
    ).order_by('company_id', '-date').distinct('company_id'):
        price_by_company[price.company_id] = price

    def row_for(project, summary):
        econ = econ_by_project.get(project.id)
        latest_price = price_by_company.get(project.company_id)
        return {
            'project_id': project.id,
            'company_id': project.company.id,
            'company_slug': project.company.slug,
            'company_name': project.company.name,
            'ticker': project.company.ticker_symbol,
            'exchange': project.company.exchange,
            'project_name': project.name,
            'project_stage': project.project_stage,
            'country': project.country,
            'commodity': project.primary_commodity,
            'grade': round(summary['grade'], 3),
            'grade_unit': summary['grade_unit'],
            'ounces': round(summary['ounces'], 0),
            'tonnes': round(summary['tonnes'], 0),
            'gold_oz': round(summary['gold_oz'], 0),
            'silver_oz': round(summary['silver_oz'], 0),
            'measured_indicated_oz': round(summary['mi_oz'], 0),
            'inferred_oz': round(summary['inferred_oz'], 0),
            'reserves_oz': round(summary['reserve_oz'], 0),
            'resource_categories': summary['categories'],
            'cutoffs': summary['cutoffs'],
            'cutoff_text': _cutoff_text(summary['cutoffs']),
            'report_date': summary['report_date'].isoformat() if summary['report_date'] else None,
            'npv_usd_m': econ.usd_millions(econ.npv_5_usd, cad_rate) if econ and econ.npv_5_usd else None,
            'irr_pct': float(econ.irr_percent) if econ and econ.irr_percent else None,
            'aisc': float(econ.aisc_per_oz) if econ and econ.aisc_per_oz else None,
            'stock_price': float(latest_price.close_price) if latest_price else None,
            'currency': latest_price.currency if latest_price else None,
        }

    def ranked(rows):
        if sort_by == 'grade':
            rows.sort(key=lambda x: x['grade'], reverse=True)
        elif sort_by == 'ounces':
            rows.sort(key=lambda x: x['ounces'], reverse=True)
        elif sort_by == 'npv':
            rows.sort(key=lambda x: x['npv_usd_m'] or 0, reverse=True)
        elif sort_by == 'aisc':
            rows.sort(key=lambda x: x['aisc'] or 9999)
        for place, row in enumerate(rows, 1):
            row['rank'] = place
        return rows

    # The list as it always was (Measured and Indicated with the Inferred),
    # and the same projects on Measured and Indicated alone. Both are built
    # whichever is asked for: a row's move is its place in one against the
    # other.
    full, mi, no_mi, below_minimum = [], [], [], []
    for project in projects:
        resources = list(project.resources.all())
        if not resources:
            continue

        # Only the newest estimate counts. A project restated in 2024 still has
        # its 2016 rows on file, and summing across vintages counted the same
        # deposit twice — True North read 4.2 Moz against a real ~2 Moz.
        dated = [r for r in resources if r.report_date]
        if dated:
            newest = max(r.report_date for r in dated)
            resources = [r for r in dated if r.report_date == newest]

        summary = summarize_resources(resources, commodity)
        if summary is None:
            continue
        if min_ounces and summary['ounces'] < min_ounces:
            continue
        row = row_for(project, summary)
        full.append(row)
        if not mi_only:
            continue

        summary_mi = summarize_resources(resources, commodity, include_inferred=False)
        if summary_mi is None:
            no_mi.append(row)
        elif min_ounces and summary_mi['ounces'] < min_ounces:
            below_minimum.append(row)
        else:
            mi.append(row_for(project, summary_mi))

    ranked(full)
    if mi_only:
        place_all = {row['project_id']: row['rank'] for row in full}
        results = ranked(mi)
        for row in results:
            row['rank_all'] = place_all[row['project_id']]
            # Positive: the row stands higher without the Inferred.
            row['rank_change'] = row['rank_all'] - row['rank']
    else:
        results = full

    data = {
        'results': results,
        'count': len(results),
        'filters': {
            'commodity': commodity,
            'sort': sort_by,
            'min_ounces': min_ounces,
            'stage': stage_filter,
            'basis': 'mi' if mi_only else 'all',
        },
        'basis_label': MI_ONLY_LABEL if mi_only else '',
        'basis_tooltip': MI_ONLY_TOOLTIP,
        'cutoff_note': CUTOFF_NOTE,
        'commodities': [c[0] for c in Project.COMMODITY_TYPES],
        'stages': [s[0] for s in Project.PROJECT_STAGES],
    }
    if mi_only:
        data['count_all'] = len(full)
        data['left'] = left_the_list(commodity, min_ounces, no_mi, below_minimum)

    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# PEER COMPARISON ENGINE
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('peers',))
def peer_comparison(request):
    """
    Compare a company against auto-detected or manual peer group.
    GET /api/tools/peer-comparison/?company_id=123
    GET /api/tools/peer-comparison/?company_ids=1,2,3,4,5
    """
    company_id = request.GET.get('company_id', '').strip()
    company_ids_raw = request.GET.get('company_ids', '')

    if company_ids_raw:
        company_ids = [int(x) for x in company_ids_raw.split(',') if x.strip().isdigit()]
    elif company_id:
        # Support both numeric ID and name/ticker search
        target = None
        if company_id.isdigit():
            target = Company.objects.filter(id=int(company_id), is_active=True).first()
        if not target:
            target = Company.objects.filter(
                Company.identity_q(company_id),
                is_active=True,
            ).first()
        # Fuzzy fallback: try each word (stripped of punctuation) for partial match
        if not target:
            import re
            words = [re.sub(r'[^\w]', '', w) for w in company_id.split()]
            words = [w for w in words if len(w) > 2]
            if words:
                q = Q(is_active=True)
                for w in words:
                    q &= Company.name_q(w)
                target = Company.objects.filter(q).first()
        if not target:
            return Response({'error': f'Company not found: {company_id}'}, status=404)
        company_id = str(target.id)

        # Find peers: same primary commodity, same exchange. The shared
        # flagship rule (flag, then most linked releases, then lowest id); the
        # alphabetical first row it replaced picked the lead asset 13 of 31.
        flagship = Project.flagship_for(target)

        if flagship:
            peer_projects = Project.objects.filter(
                primary_commodity=flagship.primary_commodity,
                is_active=True,
                company__is_active=True,
            ).exclude(company=target).values_list('company_id', flat=True).distinct()
            company_ids = [target.id] + list(peer_projects[:9])
        else:
            company_ids = [target.id]
    else:
        return Response({'error': 'Provide company_id or company_ids'}, status=400)

    companies = Company.objects.filter(id__in=company_ids, is_active=True)
    # flagship_stage read only the flagged row, and 5 of 1,359 projects are
    # flagged, so it was None for nearly every company.
    flagships = Project.flagships_for(companies.values_list('id', flat=True))
    results = []

    for company in companies:
        # Resources — newest vintage per project, category-aware (see
        # company_resource_totals; the raw Sum() double- and triple-counted)
        totals = company_resource_totals(company)
        resources = {
            'total_gold_oz': totals['gold_oz'],
            'total_silver_oz': totals['silver_oz'],
            'avg_grade': totals['avg_grade'],
            'total_tonnes': totals['tonnes'],
        }

        # Best economic study
        econ = EconomicStudy.objects.filter(
            project__company=company
        ).order_by('-release_date').first()
        # US$ millions: a study recorded in C$ is converted at the rate the
        # price fetch wrote market_cap_usd with, so P/NAV compares like with
        # like (2026-11-29; Snowline's C$3,367M had been divided as US$).
        npv_usd_m = econ.usd_millions(econ.npv_5_usd) if econ and econ.npv_5_usd else None

        # Latest market data
        latest_price = StockPrice.objects.filter(company=company).order_by('-date').first()
        market = MarketData.objects.filter(company=company).order_by('-date').first()

        # Financing totals
        financing_total = Financing.objects.filter(
            company=company, status='closed', is_deleted=False
        ).aggregate(total=Sum('amount_raised_usd'))['total'] or 0

        # Project count and stage
        projects = Project.objects.filter(company=company, is_active=True)

        market_cap = float(market.market_cap_usd) if market and market.market_cap_usd else None
        gold_oz = float(resources['total_gold_oz'] or 0)

        results.append({
            'company_id': company.id,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'exchange': company.exchange,
            'stock_price': float(latest_price.close_price) if latest_price else None,
            'currency': latest_price.currency if latest_price else None,
            'market_cap_usd': market_cap,
            'total_gold_oz': gold_oz,
            'total_silver_oz': float(resources['total_silver_oz'] or 0),
            'avg_grade_gpt': round(float(resources['avg_grade'] or 0), 3),
            'total_tonnes': float(resources['total_tonnes'] or 0),
            'ev_per_oz': round(market_cap / gold_oz, 2) if market_cap and gold_oz > 0 else None,
            'npv_usd_m': npv_usd_m,
            'p_nav': round(market_cap / (npv_usd_m * 1_000_000), 2) if market_cap and npv_usd_m and npv_usd_m > 0 else None,
            'irr_pct': float(econ.irr_percent) if econ and econ.irr_percent else None,
            'aisc': float(econ.aisc_per_oz) if econ and econ.aisc_per_oz else None,
            'total_financing_usd': float(financing_total),
            'project_count': projects.count(),
            'flagship_stage': flagships[company.id].project_stage if company.id in flagships else None,
        })

    # Insider net over 90 days (open market, CAD), one grouped query.
    from ..insider_signals import net_by_company
    insider = net_by_company([r['company_id'] for r in results])
    for r in results:
        a = insider.get(r['company_id'])
        r['insider_net_90d'] = float(a['net_value']) if a else None
        r['insider_direction'] = a['direction'] if a else None
        r['insider_buyers_90d'] = a['insiders'] if a else None

    # Sort by market cap descending
    results.sort(key=lambda x: x['market_cap_usd'] or 0, reverse=True)

    return Response({
        'peers': results,
        'count': len(results),
        'target_id': int(company_id) if company_id else None,
    })


# ============================================================================
# FINANCING FLOW TRACKER
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('top_companies', 'recent'))
def financing_flow(request):
    """
    Track financing activity trends across the sector.
    GET /api/tools/financing-flow/?months=6&commodity=&type=
    """
    try:
        months = int(request.GET.get('months', 6))
    except (ValueError, TypeError):
        return Response({'error': 'months must be an integer'}, status=400)
    commodity_filter = request.GET.get('commodity', '').strip()
    type_filter = request.GET.get('type', '').strip()

    cached_key = _tool_cache_key(
        'financing_flow', months=months, commodity=commodity_filter, type=type_filter,
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    start_date = timezone.now().date() - timedelta(days=months * 30)

    financings = Financing.objects.filter(
        announced_date__gte=start_date,
        is_deleted=False,
    ).select_related('company')

    if commodity_filter:
        company_ids = Project.objects.filter(
            primary_commodity=commodity_filter, is_active=True
        ).values_list('company_id', flat=True)
        financings = financings.filter(company_id__in=company_ids)

    if type_filter:
        financings = financings.filter(financing_type=type_filter)

    # Monthly volume trend
    monthly = financings.annotate(
        month=TruncMonth('announced_date')
    ).values('month').annotate(
        count=Count('id'),
        total_usd=Sum('amount_raised_usd'),
    ).order_by('month')

    # By financing type
    by_type = financings.values('financing_type').annotate(
        count=Count('id'),
        total_usd=Sum('amount_raised_usd'),
        avg_usd=Avg('amount_raised_usd'),
    ).order_by('-total_usd')

    # Top companies by amount raised
    top_companies = financings.values(
        'company__id', 'company__name', 'company__ticker_symbol', 'company__slug'
    ).annotate(
        count=Count('id'),
        total_usd=Sum('amount_raised_usd'),
    ).order_by('-total_usd')[:10]

    # By commodity (via projects)
    by_commodity = []
    commodity_ids = {}
    # One query for every company instead of one per financing, and the shared
    # flagship rule instead of '-is_flagship' with no tiebreak (arbitrary row
    # order for the 295 of 300 multi-project companies with no flag).
    flagships = Project.flagships_for(financings.values_list('company_id', flat=True))
    for f in financings:
        flagship = flagships.get(f.company_id)
        if flagship:
            comm = flagship.primary_commodity
            if comm not in commodity_ids:
                commodity_ids[comm] = {'commodity': comm, 'count': 0, 'total_usd': 0}
            commodity_ids[comm]['count'] += 1
            commodity_ids[comm]['total_usd'] += float(f.amount_raised_usd or 0)

    by_commodity = sorted(commodity_ids.values(), key=lambda x: x['total_usd'], reverse=True)

    # Recent notable financings
    recent = financings.order_by('-amount_raised_usd')[:15]
    recent_list = [{
        'id': f.id,
        'company_id': f.company.id,
        'company_slug': f.company.slug,
        'company_name': f.company.name,
        'ticker': f.company.ticker_symbol,
        'type': f.financing_type,
        'amount_usd': float(f.amount_raised_usd or 0),
        'price_per_share': float(f.price_per_share) if f.price_per_share else None,
        'announced_date': f.announced_date.isoformat(),
        'status': f.status,
        'has_warrants': f.has_warrants,
    } for f in recent]

    data = {
        'monthly_trend': [
            {'month': m['month'].isoformat(), 'count': m['count'], 'total_usd': float(m['total_usd'] or 0)}
            for m in monthly
        ],
        'by_type': [
            {'type': t['financing_type'], 'count': t['count'], 'total_usd': float(t['total_usd'] or 0), 'avg_usd': float(t['avg_usd'] or 0)}
            for t in by_type
        ],
        'by_commodity': by_commodity,
        'top_companies': [
            {'company_id': c['company__id'], 'company_slug': c['company__slug'], 'company_name': c['company__name'], 'ticker': c['company__ticker_symbol'], 'count': c['count'], 'total_usd': float(c['total_usd'] or 0)}
            for c in top_companies
        ],
        'recent': recent_list,
        'summary': {
            'total_count': financings.count(),
            'total_usd': float(financings.aggregate(t=Sum('amount_raised_usd'))['t'] or 0),
            'period_months': months,
        },
        'financing_types': [t[0] for t in Financing.FINANCING_TYPES],
        # Financing.amount_raised_usd is a misnomer — it stores the raise in the
        # deal's own currency, which for this universe is overwhelmingly CAD.
        # Reporting these totals as USD overstated them by the CAD/USD spread,
        # so the currency is declared rather than assumed. The `*_usd` keys keep
        # their names to avoid breaking existing callers.
        'currency': 'CAD',
        'currency_note': (
            "Amounts are in each financing's own currency, which for the "
            "TSX/TSXV/CSE listings that dominate this data is Canadian dollars. "
            "They are not converted to USD."
        ),
    }

    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# SECTOR PULSE DASHBOARD
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
def sector_pulse(request):
    """
    Real-time sector overview with metals, market breadth, and news.
    GET /api/tools/sector-pulse/
    """
    cached = cache.get('sector_pulse')
    if cached:
        return Response(cached)

    today = timezone.now().date()

    # 1. Latest metals prices
    metals_list = []
    for symbol in ['XAU', 'XAG', 'XPT', 'XPD']:
        mp = MetalPrice.objects.filter(metal=symbol).order_by('-scraped_at').first()
        if mp:
            metals_list.append({
                'symbol': symbol,
                'name': mp.get_metal_display(),
                'price': float(mp.bid_price),
                'change_pct': float(mp.change_percent),
                'updated': mp.scraped_at.isoformat(),
            })

    # 2. Market breadth - % of stocks up/down in last trading day
    latest_date = StockPrice.objects.aggregate(d=Max('date'))['d']
    if latest_date:
        day_prices = StockPrice.objects.filter(date=latest_date)
        total = day_prices.count()
        up = day_prices.filter(change_percent__gt=0).count()
        down = day_prices.filter(change_percent__lt=0).count()
        flat = total - up - down
        avg_change = day_prices.aggregate(a=Avg('change_percent'))['a'] or 0
    else:
        total = up = down = flat = 0
        avg_change = 0

    breadth = {
        'date': latest_date.isoformat() if latest_date else None,
        'total_stocks': total,
        'up': up,
        'down': down,
        'flat': flat,
        'up_pct': round(up / total * 100, 1) if total else 0,
        'avg_change_pct': round(float(avg_change), 2),
    }

    # 3. Top gainers/losers
    gainers = []
    losers = []
    if latest_date:
        top_g = StockPrice.objects.filter(date=latest_date).order_by('-change_percent')[:5]
        top_l = StockPrice.objects.filter(date=latest_date, change_percent__lt=0).order_by('change_percent')[:5]
        for sp in top_g:
            gainers.append({
                'company_id': sp.company_id,
                'company_slug': sp.company.slug,
                'company_name': sp.company.name,
                'ticker': sp.company.ticker_symbol,
                'price': float(sp.close_price),
                'change_pct': float(sp.change_percent),
            })
        for sp in top_l:
            losers.append({
                'company_id': sp.company_id,
                'company_slug': sp.company.slug,
                'company_name': sp.company.name,
                'ticker': sp.company.ticker_symbol,
                'price': float(sp.close_price),
                'change_pct': float(sp.change_percent),
            })

    # 4. Financing activity summary (last 30 days)
    thirty_days_ago = today - timedelta(days=30)
    recent_financings = Financing.objects.filter(announced_date__gte=thirty_days_ago, is_deleted=False)
    financing_summary = {
        'count_30d': recent_financings.count(),
        'total_usd_30d': float(recent_financings.aggregate(t=Sum('amount_raised_usd'))['t'] or 0),
    }

    # 5. News activity
    recent_news_count = NewsRelease.objects.filter(
        release_date__gte=today - timedelta(days=7)
    ).count()
    recent_articles_count = NewsArticle.objects.filter(
        published_at__gte=timezone.now() - timedelta(days=7)
    ).count()

    data = {
        'metals': metals_list,
        'breadth': breadth,
        'gainers': gainers,
        'losers': losers,
        'financing': financing_summary,
        'news': {
            'press_releases_7d': recent_news_count,
            'articles_7d': recent_articles_count,
        },
        'timestamp': timezone.now().isoformat(),
    }

    cache.set('sector_pulse', data, 300)
    return Response(data)


# ============================================================================
# DRILL RESULT SCANNER
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('results',))
def drill_scanner(request):
    """
    Search news releases for drill results. Returns recent drill-related news.
    GET /api/tools/drill-scanner/?commodity=gold&days=30&company=
    """
    try:
        days = min(int(request.GET.get('days', 30)), 90)
    except (ValueError, TypeError):
        return Response({'error': 'days must be an integer'}, status=400)
    commodity = request.GET.get('commodity', '')
    company_search = request.GET.get('company', '').strip()

    start_date = timezone.now().date() - timedelta(days=days)

    DRILL_KEYWORDS = [
        'drill', 'assay', 'intercept', 'metres', 'meters', 'g/t', 'gpt',
        'mineralization', 'mineralized', 'hole', 'exploration results',
        'sampling', 'trench', 'channel sample',
    ]

    q_filter = Q(release_date__gte=start_date)
    keyword_q = Q()
    for kw in DRILL_KEYWORDS:
        keyword_q |= Q(title__icontains=kw)
    # 'core' as a whole word only (\y = Postgres word boundary): the substring
    # matched "Encore" and "Score", pulling non-drill releases into the scanner
    keyword_q |= Q(title__iregex=r'\ycore\y')
    q_filter &= keyword_q

    if company_search:
        q_filter &= Company.identity_q(company_search, 'company__')

    if commodity:
        commodity_companies = Project.objects.filter(
            primary_commodity=commodity, is_active=True
        ).values_list('company_id', flat=True)
        q_filter &= Q(company_id__in=commodity_companies)

    releases = NewsRelease.objects.filter(q_filter).select_related('company').order_by('-release_date')[:50]

    results = [{
        'id': nr.id,
        'company_id': nr.company_id,
        'company_slug': nr.company.slug,
        'company_name': nr.company.name,
        'ticker': nr.company.ticker_symbol,
        'title': nr.title,
        'published_date': nr.release_date.isoformat() if nr.release_date else None,
        'url': nr.url,
    } for nr in releases]

    # Company counts
    company_counts = {}
    for r in results:
        cid = r['company_id']
        if cid not in company_counts:
            company_counts[cid] = {'company_name': r['company_name'], 'ticker': r['ticker'], 'count': 0}
        company_counts[cid]['count'] += 1

    most_active = sorted(company_counts.values(), key=lambda x: x['count'], reverse=True)[:10]

    return Response({
        'results': results,
        'count': len(results),
        'most_active_drillers': most_active,
        'period_days': days,
    })


# ============================================================================
# NEWS CATALYST CALENDAR
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('companies', 'quiet_companies'))
def catalyst_calendar(request):
    """
    Recent news releases grouped by company with activity frequency analysis.
    GET /api/tools/catalyst-calendar/?days=60&commodity=
    """
    days = int_param(request.GET, 'days', default=60, lo=1, hi=180)
    commodity = request.GET.get('commodity', '')

    start_date = timezone.now().date() - timedelta(days=days)

    releases_qs = NewsRelease.objects.filter(
        release_date__gte=start_date,
        company__is_active=True,
    ).select_related('company')

    if commodity:
        commodity_companies = Project.objects.filter(
            primary_commodity=commodity, is_active=True
        ).values_list('company_id', flat=True)
        releases_qs = releases_qs.filter(company_id__in=commodity_companies)

    # Group by company with counts and last release date
    company_data = {}
    for nr in releases_qs.order_by('-release_date'):
        cid = nr.company_id
        if cid not in company_data:
            company_data[cid] = {
                'company_id': cid,
                'company_slug': nr.company.slug,
                'company_name': nr.company.name,
                'ticker': nr.company.ticker_symbol,
                'releases': [],
                'count': 0,
                'latest_date': None,
                'earliest_date': None,
            }
        cd = company_data[cid]
        cd['count'] += 1
        pub = nr.release_date.isoformat() if nr.release_date else None
        if pub:
            if not cd['latest_date'] or pub > cd['latest_date']:
                cd['latest_date'] = pub
            if not cd['earliest_date'] or pub < cd['earliest_date']:
                cd['earliest_date'] = pub
        if len(cd['releases']) < 5:
            cd['releases'].append({
                'id': nr.id,
                'title': nr.title,
                'date': pub,
                'url': nr.url,
            })

    # Calculate days since last release and avg frequency
    for cd in company_data.values():
        if cd['latest_date']:
            from datetime import date as dt_date
            latest = dt_date.fromisoformat(cd['latest_date'])
            cd['days_since_last'] = (timezone.now().date() - latest).days
        else:
            cd['days_since_last'] = None
        if cd['count'] > 1 and cd['earliest_date'] and cd['latest_date']:
            earliest = dt_date.fromisoformat(cd['earliest_date'])
            latest = dt_date.fromisoformat(cd['latest_date'])
            span = (latest - earliest).days
            cd['avg_days_between'] = round(span / (cd['count'] - 1), 1) if span > 0 else None
        else:
            cd['avg_days_between'] = None

    # Insider filings as dated events beside the releases.
    from ..insider_signals import counts_in_window, filing_json, filings_in_window
    _ids = list(company_data.keys())
    _start, _end = timezone.now().date() - timedelta(days=days), timezone.now().date()
    insider_events = filings_in_window(_ids, _start, _end, per_company=5)
    insider_counts = counts_in_window(_ids, _start, _end)
    for cid, cd in company_data.items():
        counts = insider_counts.get(cid) or {'count': 0, 'buys': 0, 'sells': 0, 'placements': 0}
        cd['insider_trades'] = counts['count']
        cd['insider_buys'] = counts['buys']
        cd['insider_sells'] = counts['sells']
        cd['insider_placements'] = counts['placements']
        cd['insider_events'] = [filing_json(e) for e in insider_events.get(cid, [])]

    companies_list = sorted(company_data.values(), key=lambda x: x['count'], reverse=True)

    # Quiet companies (no news in last 30 days but had news before)
    quiet = [c for c in companies_list if c['days_since_last'] and c['days_since_last'] > 30]

    # Weekly news volume
    weekly = releases_qs.annotate(
        week=TruncWeek('release_date')
    ).values('week').annotate(count=Count('id')).order_by('week')

    return Response({
        'companies': companies_list[:50],
        'quiet_companies': quiet[:20],
        'weekly_volume': [{'week': w['week'].isoformat(), 'count': w['count']} for w in weekly],
        'total_releases': releases_qs.count(),
        'period_days': days,
    })


# ============================================================================
# PORTFOLIO X-RAY
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('holdings',))
def portfolio_xray(request):
    """
    Analyze a set of companies for exposure, diversification, and risk.
    GET /api/tools/portfolio-xray/?company_ids=1,2,3,4,5
    """
    company_ids_raw = request.GET.get('company_ids', '')
    if not company_ids_raw:
        return Response({'error': 'Provide company_ids (comma-separated)'}, status=400)

    company_ids = [int(x) for x in company_ids_raw.split(',') if x.strip().isdigit()]
    if not company_ids:
        return Response({'error': 'No valid company IDs provided'}, status=400)

    companies = Company.objects.filter(id__in=company_ids, is_active=True)

    # Build portfolio analysis
    holdings = []
    commodity_exposure = {}
    country_exposure = {}
    stage_exposure = {}
    total_market_cap = 0
    # Commodity, country and stage exposure all follow the flagship; the
    # alphabetical first row it replaced was the lead asset 13 times in 31.
    flagships = Project.flagships_for(companies.values_list('id', flat=True))

    for company in companies:
        projects = Project.objects.filter(company=company, is_active=True)
        latest_price = StockPrice.objects.filter(company=company).order_by('-date').first()
        market = MarketData.objects.filter(company=company).order_by('-date').first()
        # Newest vintage per project, category-aware (raw Sum double-counted)
        resources = company_resource_totals(company)

        mcap = float(market.market_cap_usd) if market and market.market_cap_usd else 0
        total_market_cap += mcap

        # Upcoming financing risk
        open_financings = Financing.objects.filter(
            company=company, status__in=['announced', 'closing'], is_deleted=False
        ).count()

        flagship = flagships.get(company.id)

        holdings.append({
            'company_id': company.id,
            'company_slug': company.slug,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'exchange': company.exchange,
            'stock_price': float(latest_price.close_price) if latest_price else None,
            'change_pct': float(latest_price.change_percent) if latest_price else None,
            'market_cap_usd': mcap,
            'gold_oz': float(resources['gold_oz'] or 0),
            'silver_oz': float(resources['silver_oz'] or 0),
            'project_count': projects.count(),
            'commodity': flagship.primary_commodity if flagship else None,
            'country': flagship.country if flagship else None,
            'stage': flagship.project_stage if flagship else None,
            'open_financings': open_financings,
        })

        # Exposure tracking
        if flagship:
            comm = flagship.primary_commodity
            commodity_exposure[comm] = commodity_exposure.get(comm, 0) + 1
            country = flagship.country
            country_exposure[country] = country_exposure.get(country, 0) + 1
            stage = flagship.project_stage
            stage_exposure[stage] = stage_exposure.get(stage, 0) + 1

    total_companies = len(holdings)

    def to_pct_list(d):
        return sorted([
            {'name': k, 'count': v, 'pct': round(v / total_companies * 100, 1) if total_companies else 0}
            for k, v in d.items()
        ], key=lambda x: x['count'], reverse=True)

    # Dilution risk: companies with open financings
    dilution_risks = [h for h in holdings if h['open_financings'] > 0]

    return Response({
        'holdings': holdings,
        'count': total_companies,
        'total_market_cap_usd': total_market_cap,
        'commodity_exposure': to_pct_list(commodity_exposure),
        'country_exposure': to_pct_list(country_exposure),
        'stage_exposure': to_pct_list(stage_exposure),
        'dilution_risks': dilution_risks,
    })


# ============================================================================
# PROPERTY VALUATION TOOL
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('listings',))
def property_valuation(request):
    """
    Property comparables and valuation benchmarks.
    GET /api/tools/property-valuation/?mineral=gold&country=Canada
    """
    mineral = request.GET.get('mineral', '')
    country = request.GET.get('country', '')

    listings = PropertyListing.objects.filter(
        status='active'
    ).select_related('prospector').order_by('-created_at')

    if mineral:
        listings = listings.filter(primary_mineral__iexact=mineral)
    if country:
        # `country` is stored as a short code (CA, US); accept either code or display name
        code = country.strip()
        for c_code, c_label in PropertyListing.COUNTRIES:
            if c_label.lower() == code.lower():
                code = c_code
                break
        listings = listings.filter(country__iexact=code)

    results = []
    for p in listings[:30]:
        hectares = float(p.total_hectares) if p.total_hectares else None
        price = float(p.asking_price) if p.asking_price else None
        price_per_ha = round(price / hectares, 2) if price and hectares and hectares > 0 else None

        # No single `location` column — compose one from the geographic fields.
        location = ', '.join(
            part for part in (p.nearest_town, p.region_district, p.province_state) if part
        )

        results.append({
            'id': p.id,
            'slug': p.slug,
            'title': p.title,
            'location': location,
            'country': p.get_country_display(),
            'primary_mineral': p.primary_mineral,
            'exploration_stage': p.exploration_stage,
            'total_hectares': hectares,
            'asking_price': price,
            'price_currency': p.price_currency,
            'price_per_hectare': price_per_ha,
            'listing_type': p.listing_type,
        })

    # Benchmarks
    priced = [r for r in results if r['price_per_hectare']]
    benchmarks = {}
    if priced:
        prices = [r['price_per_hectare'] for r in priced]
        benchmarks = {
            'avg_price_per_ha': round(sum(prices) / len(prices), 2),
            'min_price_per_ha': min(prices),
            'max_price_per_ha': max(prices),
            # statistics.median averages the middle pair for even-sized
            # samples; indexing [n // 2] took the upper-middle element only
            'median_price_per_ha': round(statistics.median(prices), 2),
            'sample_size': len(priced),
        }

    # Distinct values for filters
    active = PropertyListing.objects.filter(status='active')
    minerals = list(active.values_list('primary_mineral', flat=True).distinct().order_by('primary_mineral'))
    country_codes = active.values_list('country', flat=True).distinct().order_by('country')
    country_labels = dict(PropertyListing.COUNTRIES)
    countries = [country_labels.get(c, c) for c in country_codes]

    return Response({
        'listings': results,
        'count': len(results),
        'benchmarks': benchmarks,
        'filters': {
            'minerals': minerals,
            'countries': countries,
        },
        # Let the frontend distinguish "no match for your filters" from
        # "the marketplace has no active listings yet".
        'total_active_listings': active.count(),
    })


# ============================================================================
# STOCK PERFORMANCE COMPARATOR
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('series', 'summary'))
def stock_comparison(request):
    """
    Compare normalized share-price performance of up to 10 companies.
    GET /api/tools/stock-comparison/?company_ids=1,2,3&days=90

    With no company_ids, returns just the available-companies list (those
    that have price history) so the frontend can populate its picker.
    Each series is normalized to the close on or before the window's first
    day = 0% (the briefing's window, core/briefing_prices, the one Socrates'
    comparison tool reads) so curves are comparable regardless of share price
    and every company is measured over the same span.
    """
    days = int_param(request.GET, 'days', default=90, lo=7, hi=400)
    company_ids = int_list_param(request.GET, 'company_ids', limit=10)

    cached_key = _tool_cache_key('stock_comparison', days=days, company_ids=company_ids)
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    # Companies that have price history - powers the frontend company picker.
    priced_ids = StockPrice.objects.values_list('company_id', flat=True).distinct()
    available_companies = [
        {
            'id': c.id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'exchange': c.exchange,
        }
        for c in Company.objects.filter(
            id__in=priced_ids, is_active=True
        ).order_by('name')
    ]

    # Every company over the same span, the briefing's (core/briefing_prices),
    # as Socrates' comparison tool reads it: from the last close on or before
    # `session - days` to the last close on or before the session. Until
    # 2026-12-06 each was measured from its own first close inside the window,
    # so a thinly traded name was compared over a shorter span than the rest
    # and ranked differently here than in an answer (the owner's choice).
    from core.briefing_prices import (
        add_carried_bases, closes_by_company, index_session, move_pct, read_window,
        session_date,
    )
    from core.trading_calendar import today_et

    series = []
    summary = []
    companies = {
        c.id: c for c in Company.objects.filter(id__in=company_ids, is_active=True)
    }
    wanted = [cid for cid in company_ids if cid in companies]
    closes = closes_by_company(wanted, today_et(), days)
    session = session_date(closes, today_et(), index_session())
    add_carried_bases(closes, session, days)

    for cid in wanted:
        company = companies[cid]
        rows = closes.get(cid, [])
        window = read_window(rows, session, days)
        base_row = window.base if window is not None else None
        # Rows on or before the session, from the base on: the chart's points.
        points_rows = [
            r for r in rows
            if base_row is not None and base_row.date <= r.date <= window.latest.date
        ]
        if window is None or base_row is None or len(points_rows) < 2:
            summary.append({
                'company_id': cid,
                'company_slug': company.slug,
                'company_name': company.name,
                'ticker': company.ticker_symbol,
                'error': 'Not enough price history in this window.',
            })
            continue

        base = float(base_row.close_price)
        window_start = session - timedelta(days=days) if session else window.start
        points = []
        daily_returns = []
        prev_close = None
        for p in points_rows:
            close = float(p.close_price)
            # The close carried into the window (the last one on or before its
            # first day) is plotted on that day: the chart starts where the
            # others start, and the summary names the close's own date.
            plotted = max(p.date, window_start) if p is base_row else p.date
            points.append({
                'date': plotted.isoformat(),
                'close': round(close, 4),
                'pct': round((close - base) / base * 100, 2) if base else 0,
            })
            if prev_close:
                daily_returns.append((close - prev_close) / prev_close)
            prev_close = close

        last = window.latest
        end_close = float(last.close_price)
        volatility = (
            round(statistics.pstdev(daily_returns) * 100, 2)
            if len(daily_returns) >= 2 else None
        )
        change = move_pct(last.close_price, base_row.close_price)

        series.append({
            'company_id': cid,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'currency': last.currency,
            'points': points,
        })
        summary.append({
            'company_id': cid,
            'company_slug': company.slug,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'currency': last.currency,
            'start_date': base_row.date.isoformat(),
            'start_price': round(base, 4),
            'end_date': last.date.isoformat(),
            'end_price': round(end_close, 4),
            # None outside the feed's 5x band: a feed error or an unrestated
            # consolidation, not a move.
            'pct_change': change,
            'daily_volatility_pct': volatility,
            'data_points': len(points_rows),
            **({} if change is not None else {
                'note': "The move is outside the feed's 5x band: a feed error "
                        "or an unrestated consolidation, so no change is given."}),
        })

    # Rank best-to-worst by % change; rows with errors sink to the bottom.
    summary.sort(
        key=lambda s: s['pct_change'] if s.get('pct_change') is not None else -9e9,
        reverse=True,
    )

    data = {
        'available_companies': available_companies,
        'series': series,
        'summary': summary,
        'days': days,
        # One span for every company: the close on or before `window_start`
        # to the close on or before `session`.
        'session': session.isoformat() if session else None,
        'window_start': (session - timedelta(days=days)).isoformat() if session else None,
    }
    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# RESOURCE GROWTH TRACKER
# ============================================================================

# Resource categories that can be summed without double-counting. 'mni'
# (Measured & Indicated combined) and reserve categories overlap these.
_ADDITIVE_RESOURCE_CATEGORIES = ['inferred', 'indicated', 'measured']
_RESERVE_CATEGORIES = ['proven', 'probable']


@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('projects',))
def resource_growth(request):
    """
    Show how a company's mineral resource estimates evolved over time.
    GET /api/tools/resource-growth/?company_id=1

    With no company_id, returns just the available-companies list (those that
    have resource estimates on record) for the frontend picker.
    """
    cached_key = _tool_cache_key(
        'resource_growth', company_id=request.GET.get('company_id', '').strip(),
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    # Companies that have resource estimates - powers the frontend picker.
    res_company_ids = ResourceEstimate.objects.values_list(
        'project__company_id', flat=True
    ).distinct()
    available_companies = [
        {
            'id': c.id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'exchange': c.exchange,
        }
        for c in Company.objects.filter(
            id__in=res_company_ids, is_active=True
        ).order_by('name')
    ]

    company_id_raw = request.GET.get('company_id', '').strip()
    if not company_id_raw.isdigit():
        # With no company: the sector line too, so the page can state what
        # the data shows before one is picked (core/tool_sector.py).
        from ..tool_sector import resource_sector
        return Response({'available_companies': available_companies, 'projects': [],
                         'sector': resource_sector()})

    company = Company.objects.filter(id=int(company_id_raw), is_active=True).first()
    if not company:
        return Response({'error': 'Company not found'}, status=404)

    cat_display = dict(ResourceEstimate.RESOURCE_CATEGORIES)
    projects_out = []

    for project in Project.objects.filter(company=company):
        estimates = ResourceEstimate.objects.filter(
            project=project
        ).order_by('report_date')

        # Group estimate rows by report date (one report lists several categories).
        by_date = {}
        for est in estimates:
            by_date.setdefault(est.report_date.isoformat(), []).append(est)
        if not by_date:
            continue

        timeline = []
        for report_date, rows in sorted(by_date.items()):
            categories = []
            additive_gold = 0.0
            additive_silver = 0.0
            additive_tonnes = 0.0
            reserve_gold = 0.0
            for r in rows:
                gold_oz = float(r.gold_ounces or 0)
                silver_oz = float(r.silver_ounces or 0)
                tonnes = float(r.tonnes or 0)
                if r.category in _ADDITIVE_RESOURCE_CATEGORIES:
                    additive_gold += gold_oz
                    additive_silver += silver_oz
                    additive_tonnes += tonnes
                elif r.category in _RESERVE_CATEGORIES:
                    reserve_gold += gold_oz
                categories.append({
                    'category': cat_display.get(r.category, r.category),
                    'tonnes': tonnes,
                    'gold_grade_gpt': float(r.gold_grade_gpt) if r.gold_grade_gpt else None,
                    'gold_ounces': float(r.gold_ounces) if r.gold_ounces else None,
                    'silver_ounces': float(r.silver_ounces) if r.silver_ounces else None,
                    'copper_grade_pct': (
                        float(r.copper_grade_pct) if r.copper_grade_pct else None
                    ),
                })
            timeline.append({
                'report_date': report_date,
                'standard': rows[0].get_standard_display(),
                'categories': categories,
                # Per-metric resource totals (Inferred + Indicated + Measured).
                # The frontend charts whichever metric suits the commodity.
                'resource_gold_oz': round(additive_gold, 0),
                'resource_silver_oz': round(additive_silver, 0),
                'resource_tonnes': round(additive_tonnes, 0),
                'reserve_gold_oz': round(reserve_gold, 0),
            })

        projects_out.append({
            'project_id': project.id,
            'project_name': project.name,
            'primary_commodity': project.primary_commodity,
            'estimate_count': len(timeline),
            'timeline': timeline,
        })

    data = {
        'available_companies': available_companies,
        'company': {
            'id': company.id,
            'name': company.name,
            'ticker': company.ticker_symbol,
        },
        'projects': projects_out,
    }
    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# DILUTION TRACKER
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('financings',))
def dilution_tracker(request):
    """
    Show a company's share-dilution history from its financing record.
    GET /api/tools/dilution-tracker/?company_id=1

    With no company_id, returns just the available-companies list (those that
    have financing records) for the frontend picker.
    """
    cached_key = _tool_cache_key(
        'dilution_tracker', company_id=request.GET.get('company_id', '').strip(),
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    # Companies that have financing records - powers the frontend picker.
    fin_company_ids = Financing.objects.filter(
        is_deleted=False
    ).values_list('company_id', flat=True).distinct()
    available_companies = [
        {
            'id': c.id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'exchange': c.exchange,
        }
        for c in Company.objects.filter(
            id__in=fin_company_ids, is_active=True
        ).order_by('name')
    ]

    company_id_raw = request.GET.get('company_id', '').strip()
    if not company_id_raw.isdigit():
        # With no company: the sector line too, so the page can state what
        # the data shows before one is picked (core/tool_sector.py).
        from ..tool_sector import dilution_sector
        return Response({'available_companies': available_companies, 'financings': [],
                         'sector': dilution_sector()})

    company = Company.objects.filter(id=int(company_id_raw), is_active=True).first()
    if not company:
        return Response({'error': 'Company not found'}, status=404)

    today = timezone.now().date()
    financings = list(Financing.objects.filter(
        company=company, is_deleted=False
    ).prefetch_related('structures').order_by('announced_date'))

    # Insider take-up of each round (SEDI placement filings), one query.
    from ..insider_signals import participation_by_financing, participation_json
    participation = participation_by_financing(financings)

    # A round before a consolidation issued shares of its day; the running
    # total and the share of today's count are in today's shares
    # (core/share_terms.py). Strike Point read 123% until 2026-11-28.
    from ..share_terms import current_counts, describe
    from .warrant_radar import live_warrant_terms
    in_current_terms, known = current_counts(company.id, financings)

    rows = []
    cumulative_shares = 0
    total_shares = 0
    total_raised = 0.0
    active_warrant_tranches = 0

    for f in financings:
        # Every class of security the round sold (Financing.securities_issued):
        # the flat column is the first class alone, and the tracker read a
        # units-plus-flow-through round as its units only until 2026-11-27.
        shares = f.securities_issued or 0
        current_terms = in_current_terms.get(f.id) or 0
        # Subscription receipts still in escrow are not shares yet
        # (Financing.receipts_in_escrow): listed, left out of the counts.
        in_escrow = bool(f.receipts_in_escrow)
        if not in_escrow:
            cumulative_shares += current_terms
            total_shares += current_terms
        total_raised += float(f.amount_raised_usd or 0)
        # Every unit class with warrants still outstanding, as the Warrant
        # Radar counts them (live_warrant_terms); the flat columns are the
        # round's first unit class alone.
        live = live_warrant_terms(f, today)
        warrant_active = bool(live)
        active_warrant_tranches += len(live)
        strike, expiry = f.warrant_strike_price, f.warrant_expiry_date
        if live and not (expiry and expiry >= today):
            # The first class has lapsed and a later one has not: show that one.
            strike, expiry = live[0]
        rows.append({
            'id': f.id,
            'announced_date': f.announced_date.isoformat(),
            'financing_type': f.financing_type,
            'status': f.status,
            'amount_raised_usd': float(f.amount_raised_usd or 0),
            'shares_issued': shares or None,
            'shares_in_current_terms': current_terms or None,
            'cumulative_shares': cumulative_shares,
            'receipts_in_escrow': in_escrow,
            'price_per_share': float(f.price_per_share) if f.price_per_share else None,
            'has_warrants': f.has_warrants,
            'warrant_strike_price': float(strike) if strike else None,
            'warrant_expiry_date': expiry.isoformat() if expiry else None,
            'warrant_active': warrant_active,
            'insider_participation': participation_json(participation.get(f.id)),
        })

    shares_outstanding = company.shares_outstanding
    issued_pct = None
    if shares_outstanding and total_shares:
        issued_pct = round(total_shares / float(shares_outstanding) * 100, 1)

    data = {
        'available_companies': available_companies,
        'company': {
            'id': company.id,
            'name': company.name,
            'ticker': company.ticker_symbol,
        },
        'summary': {
            'current_shares_outstanding': shares_outstanding,
            'financing_count': len(rows),
            'total_shares_issued': total_shares or None,
            'total_capital_raised_usd': round(total_raised, 0),
            'issued_shares_pct_of_current': issued_pct,
            'active_warrant_tranches': active_warrant_tranches,
            'rounds_in_escrow': sum(1 for r in rows if r['receipts_in_escrow']),
            'rounds_with_insider_participation': sum(1 for r in rows if r['insider_participation']),
            # Consolidations the counts were converted across.
            'consolidations': describe(known),
        },
        'financings': rows,
    }
    # Whether the Dilution Receipt (core/dilution_receipt.py) has a picture for
    # this company, so the page links it only then. Never worth failing the
    # tracker over.
    try:
        from ..dilution_receipt import receipt_data
        data['receipt'] = not receipt_data(company).get('reason')
    except Exception:  # noqa: BLE001
        logger.exception('dilution tracker: receipt check failed for company %s', company.id)
        data['receipt'] = False
    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# UNUSUAL ACTIVITY DETECTOR
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(window=('series',), truncate=('flagged_days',))
def unusual_activity(request):
    """
    Detect trading-volume spikes for a company and cross-reference news.
    GET /api/tools/unusual-activity/?company_id=1&days=90&volume_multiple=2.5

    With no company_id, returns just the available-companies list (those that
    have price history) for the frontend picker.
    """
    ua_days = int_param(request.GET, 'days', default=90, lo=30, hi=365)
    ua_multiple = float(decimal_param(
        request.GET, 'volume_multiple', default=Decimal('2.5'),
        lo=Decimal('1.5'), hi=Decimal('10'),
    ))
    cached_key = _tool_cache_key(
        'unusual_activity', company_id=request.GET.get('company_id', '').strip(),
        days=ua_days, volume_multiple=ua_multiple,
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    # Companies that have price history - powers the frontend picker.
    priced_ids = StockPrice.objects.values_list('company_id', flat=True).distinct()
    available_companies = [
        {
            'id': c.id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'exchange': c.exchange,
        }
        for c in Company.objects.filter(
            id__in=priced_ids, is_active=True
        ).order_by('name')
    ]

    company_id_raw = request.GET.get('company_id', '').strip()
    if not company_id_raw.isdigit():
        return Response({
            'available_companies': available_companies,
            'series': [],
            'flagged_days': [],
        })

    company = Company.objects.filter(id=int(company_id_raw), is_active=True).first()
    if not company:
        return Response({'error': 'Company not found'}, status=404)

    days = ua_days
    multiple = ua_multiple
    trail = 20  # trailing trading days for the volume baseline

    # Over-fetch so the earliest days in the window still have a baseline.
    history = list(
        StockPrice.objects.filter(
            company=company,
            date__gte=timezone.now().date() - timedelta(days=days + 45),
        ).order_by('date')
    )

    base = {
        'available_companies': available_companies,
        'company': {
            'id': company.id,
            'name': company.name,
            'ticker': company.ticker_symbol,
        },
        'window_days': days,
        'volume_multiple': multiple,
    }

    # Insider trades over the window: a spike is often an insider buying or
    # selling, and SEDI gives them five days to file, so match on ±5 days.
    from ..insider_signals import filing_json, filings_in_window
    today = timezone.now().date()
    insider_rows = filings_in_window(
        [company.id], today - timedelta(days=days + 5), today, categories=('open_market',),
        per_company=200,
    ).get(company.id, [])

    if len(history) < trail + 5:
        data = {
            **base,
            'series': [],
            'flagged_days': [],
            'summary': {'trading_days': 0, 'unusual_days': 0, 'unexplained_days': 0},
            'message': 'Not enough price history to assess unusual volume.',
        }
        cache.set(cached_key, data, 600)
        return Response(data)

    news = list(
        NewsRelease.objects.filter(
            company=company, release_date__gte=history[0].date,
        ).order_by('release_date')
    )

    scan_start = timezone.now().date() - timedelta(days=days)
    series = []
    flagged_days = []

    for i in range(trail, len(history)):
        day = history[i]
        if day.date < scan_start or not day.volume:
            continue
        window = [h.volume for h in history[i - trail:i] if h.volume]
        if len(window) < 5:
            continue
        avg = sum(window) / len(window)
        if avg <= 0:
            continue
        ratio = day.volume / avg
        flagged = ratio >= multiple
        series.append({
            'date': day.date.isoformat(),
            'volume': day.volume,
            'trailing_avg_volume': int(avg),
            'volume_ratio': round(ratio, 2),
            'price_change_pct': float(day.change_percent or 0),
            'flagged': flagged,
        })
        if flagged:
            related = [
                n for n in news if abs((n.release_date - day.date).days) <= 2
            ]
            related_insiders = [
                f for f in insider_rows if -5 <= (f['date'] - day.date).days <= 5
            ]
            flagged_days.append({
                'date': day.date.isoformat(),
                'volume': day.volume,
                'trailing_avg_volume': int(avg),
                'volume_ratio': round(ratio, 1),
                'price_change_pct': float(day.change_percent or 0),
                # Any release used to count, so an AGM notice or a conference
                # listing marked a spike "explained" and hid it from the
                # unexplained count. Nearby routine releases are still listed.
                'explained': bool(related_insiders or any(n.is_material for n in related)),
                'related_news': [
                    {
                        'title': n.title,
                        'date': n.release_date.isoformat(),
                        'type': n.get_release_type_display(),
                        'url': n.url,
                    }
                    for n in related[:3]
                ],
                'related_insiders': [filing_json(f) for f in related_insiders[:3]],
            })

    flagged_days.sort(key=lambda d: d['volume_ratio'], reverse=True)

    data = {
        **base,
        'series': series,
        'flagged_days': flagged_days,
        'summary': {
            'trading_days': len(series),
            'unusual_days': len(flagged_days),
            'unexplained_days': sum(1 for d in flagged_days if not d['explained']),
            'insider_days': sum(1 for d in flagged_days if d['related_insiders']),
        },
    }
    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# CATALYST IMPACT ANALYZER
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('events',))
def catalyst_impact(request):
    """
    Event study: how a company's share price historically reacted to each
    TYPE of news, measured at 1, 5 and 20 trading days after the release.
    GET /api/tools/catalyst-impact/?company_id=1&days=365

    With no company_id, returns just the available-companies list (those with
    price history) for the frontend picker.
    """
    ci_days = int_param(request.GET, 'days', default=365, lo=90, hi=1095)
    cached_key = _tool_cache_key(
        'catalyst_impact', company_id=request.GET.get('company_id', '').strip(),
        days=ci_days,
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    # Companies that have price history - powers the frontend picker.
    priced_ids = StockPrice.objects.values_list('company_id', flat=True).distinct()
    available_companies = [
        {
            'id': c.id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'exchange': c.exchange,
        }
        for c in Company.objects.filter(
            id__in=priced_ids, is_active=True
        ).order_by('name')
    ]

    company_id_raw = request.GET.get('company_id', '').strip()
    if not company_id_raw.isdigit():
        return Response({
            'available_companies': available_companies,
            'by_catalyst_type': [],
            'events': [],
        })

    company = Company.objects.filter(id=int(company_id_raw), is_active=True).first()
    if not company:
        return Response({'error': 'Company not found'}, status=404)

    days = ci_days

    # Full price history as an ordered list so we can step trading days.
    prices = list(
        StockPrice.objects.filter(company=company).order_by('date')
    )
    base = {
        'available_companies': available_companies,
        'company': {
            'id': company.id,
            'name': company.name,
            'ticker': company.ticker_symbol,
        },
        'window_days': days,
    }

    if len(prices) < 22:
        data = {
            **base,
            'total_events': 0,
            'by_catalyst_type': [],
            'events': [],
            'message': (
                'Not enough price history for an event study '
                '(need 20+ trading days).'
            ),
        }
        cache.set(cached_key, data, 600)
        return Response(data)

    price_dates = [p.date for p in prices]
    cutoff = timezone.now().date() - timedelta(days=days)
    news = NewsRelease.objects.filter(
        company=company, release_date__gte=cutoff,
    ).order_by('release_date')

    horizons = [('1d', 1), ('5d', 5), ('20d', 20)]
    type_display = dict(NewsRelease.RELEASE_TYPES)
    by_type = {}  # release_type -> {'1d': [...], '5d': [...], '20d': [...]}
    events = []

    first_price_date = price_dates[0]
    for ev in news:
        # Skip events that predate the price history - anchoring them to the
        # first available day would yield a spurious, identical "reaction"
        # for every such event.
        if ev.release_date < first_price_date:
            continue
        # First trading day on/after the release date.
        idx = next(
            (i for i, d in enumerate(price_dates) if d >= ev.release_date), None
        )
        if idx is None:
            continue
        base_price = float(prices[idx].close_price or 0)
        if base_price <= 0:
            continue

        reactions = {}
        for label, offset in horizons:
            tgt = idx + offset
            if tgt < len(prices) and prices[tgt].close_price:
                reactions[label] = round(
                    (float(prices[tgt].close_price) - base_price)
                    / base_price * 100, 2,
                )
            else:
                reactions[label] = None

        bucket = by_type.setdefault(
            ev.release_type, {'1d': [], '5d': [], '20d': []}
        )
        for label, _ in horizons:
            if reactions[label] is not None:
                bucket[label].append(reactions[label])

        events.append({
            'date': ev.release_date.isoformat(),
            'title': ev.title,
            'release_type': type_display.get(ev.release_type, ev.release_type),
            'url': ev.url,
            'change_1d': reactions['1d'],
            'change_5d': reactions['5d'],
            'change_20d': reactions['20d'],
        })

    by_catalyst_type = []
    for rtype, hd in by_type.items():
        entry = {
            'release_type': type_display.get(rtype, rtype),
            'event_count': max(len(hd['1d']), len(hd['5d']), len(hd['20d'])),
        }
        for label, _ in horizons:
            vals = hd[label]
            entry[f'avg_{label}'] = (
                round(sum(vals) / len(vals), 2) if vals else None
            )
            entry[f'sample_{label}'] = len(vals)
        by_catalyst_type.append(entry)

    by_catalyst_type.sort(key=lambda e: e['event_count'], reverse=True)
    events.sort(key=lambda e: e['date'], reverse=True)

    data = {
        **base,
        'total_events': len(events),
        'by_catalyst_type': by_catalyst_type,
        'events': events,
    }
    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# PROJECT DUE-DILIGENCE RETRIEVAL
# ============================================================================

@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(truncate=('sections', 'source_documents'))
def due_diligence(request):
    """
    Structured due-diligence retrieval: ranked NI 43-101 report passages that
    answer a question for one company (RAG hybrid search, no LLM synthesis).
    GET /api/tools/due-diligence/?company_id=1&question=metallurgical recovery

    With no company_id/question, returns just the available-companies list
    (those that have processed documents) for the frontend picker.
    """
    from core.models import DocumentChunk

    # Companies that have processed report content - powers the picker.
    doc_company_ids = DocumentChunk.objects.values_list(
        'document__company_id', flat=True,
    ).distinct()
    available_companies = [
        {
            'id': c.id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'exchange': c.exchange,
        }
        for c in Company.objects.filter(
            id__in=doc_company_ids, is_active=True,
        ).order_by('name')
    ]

    company_id_raw = request.GET.get('company_id', '').strip()
    question = request.GET.get('question', '').strip()
    if not company_id_raw.isdigit() or not question:
        return Response({
            'available_companies': available_companies,
            'sections': [],
        })

    company = Company.objects.filter(id=int(company_id_raw), is_active=True).first()
    if not company:
        return Response({'error': 'Company not found'}, status=404)

    max_sections = int_param(request.GET, 'max_sections', default=8, lo=1, hi=15)

    cached_key = _tool_cache_key(
        'due_diligence', company_id=company.id, question=question,
        max_sections=max_sections,
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    try:
        from mcp_servers.rag_utils import get_rag_manager
        results = get_rag_manager().search_documents(
            query=question, n_results=max_sections, filter_company=company.name,
        )
    except Exception as e:
        logger.error(f"due_diligence RAG search failed: {e}")
        return Response(
            {'error': 'Document search failed. Please try again.'},
            status=500,
        )

    # Resolve each passage's real Document by exact chunk-text match. The
    # hybrid search's BM25 branch returns thin metadata without document
    # titles, so trusting result metadata alone yields "Unknown report".
    texts = [r.get('text', '') for r in results if r.get('text')]
    chunk_doc = {}
    if texts:
        for ch in DocumentChunk.objects.filter(
            text__in=texts,
        ).select_related('document'):
            chunk_doc.setdefault(ch.text, ch.document)

    sections = []
    documents_seen = {}
    for idx, r in enumerate(results, 1):
        text = r.get('text', '')
        meta = r.get('metadata', {}) or {}
        doc = chunk_doc.get(text)
        if doc is not None:
            doc_id = doc.id
            title = _clean_doc_title(doc.title)
            doc_date = (
                doc.document_date.isoformat() if doc.document_date else None
            )
            doc_type = doc.document_type
        else:
            doc_id = meta.get('document_id')
            title = _clean_doc_title(meta.get('document_title')) or 'Unknown report'
            doc_date = meta.get('document_date')
            doc_type = meta.get('document_type')
        if doc_id is not None:
            documents_seen.setdefault(doc_id, title)
        sections.append({
            'rank': idx,
            'text': text,
            'document_id': doc_id,
            'document_title': title,
            'document_date': doc_date,
            'document_type': doc_type,
        })

    data = {
        'available_companies': available_companies,
        'company': {
            'id': company.id,
            'name': company.name,
            'ticker': company.ticker_symbol,
        },
        'question': question,
        'sections': sections,
        'source_documents': [
            {'document_id': k, 'title': v} for k, v in documents_seen.items()
        ],
    }
    cache.set(cached_key, data, 600)
    return Response(data)


# ============================================================================
# METAL LEVERAGE ANALYZER  (Stock-Metal Price Correlation)
# ============================================================================

# Maps a Project.primary_commodity to its closest MetalPrice symbol so the
# frontend can pre-select a sensible default for a chosen company.
_COMMODITY_TO_METAL = {
    'gold': 'XAU',
    'silver': 'XAG',
    'platinum': 'XPT',
    'palladium': 'XPD',
    'copper': 'CU',
    'nickel': 'NI',
    'lithium': 'LI',
    'cobalt': 'CO',
    'rare_earths': 'REE',
    'uranium': 'U',
}


def _pearson(xs, ys):
    """Pearson correlation of two equal-length numeric sequences."""
    n = len(xs)
    if n < 3:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = sum((x - mx) ** 2 for x in xs)
    dy = sum((y - my) ** 2 for y in ys)
    denom = (dx * dy) ** 0.5
    if denom == 0:
        return None
    return num / denom


@api_view(['GET'])
@permission_classes([AllowAny])
@tier_gated(stub=('companies',), truncate=('heatmap',))
def metal_correlation(request):
    """
    Stock-metal price correlation analytics.

    For each selected company, computes daily-return correlation, beta
    (sensitivity), R-squared, and a volatility-based leverage ratio against
    a chosen metal's daily price series over a configurable window. Returns
    normalized price series for chart overlay and a pairwise correlation
    matrix for the heatmap.

    GET /api/tools/metal-correlation/?metal=XAU&company_ids=1,2,3&days=180

    With no params, returns the available metals + companies that have at
    least one stock-price record, so the frontend can render the picker.
    """
    mc_metal = request.GET.get('metal', '').strip().upper()
    mc_company_ids = int_list_param(request.GET, 'company_ids', limit=10)
    mc_days = int_param(request.GET, 'days', default=180, lo=30, hi=730)
    cached_key = _tool_cache_key(
        'metal_correlation', metal=mc_metal, company_ids=mc_company_ids, days=mc_days,
    )
    cached = cache.get(cached_key)
    if cached:
        return Response(cached)

    # Pickers: every company with any price history, every metal with any
    # scraped price. Cheaper than instantiating model objects for the metal
    # list — we only need the labels.
    priced_ids = StockPrice.objects.values_list('company_id', flat=True).distinct()

    # Bulk-map company_id → flagship primary_commodity in a single query so
    # the per-company `suggested_metal` lookup isn't N+1 (~500 companies
    # used to push this endpoint above 60s on a cold cache).
    company_commodity = {}
    for p in Project.objects.filter(
        company_id__in=priced_ids, is_active=True,
    ).order_by('company_id', '-is_flagship').values('company_id', 'primary_commodity'):
        company_commodity.setdefault(p['company_id'], p['primary_commodity'])

    available_companies = [
        {
            'id': c.id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'exchange': c.exchange,
            # Closest metal symbol based on flagship/primary project's commodity.
            # Lets the frontend pre-select a sensible default per company.
            'suggested_metal': _COMMODITY_TO_METAL.get(
                company_commodity.get(c.id) or '', None,
            ),
        }
        for c in Company.objects.filter(
            id__in=priced_ids, is_active=True,
        ).order_by('name')
    ]
    metals_with_data = set(
        MetalPrice.objects.values_list('metal', flat=True).distinct()
    )
    available_metals = [
        {'symbol': sym, 'name': name}
        for sym, name in MetalPrice.METAL_CHOICES
        if sym in metals_with_data
    ]

    metal = mc_metal
    company_ids = mc_company_ids

    base_payload = {
        'available_companies': available_companies,
        'available_metals': available_metals,
    }

    if not metal or not company_ids:
        return Response({**base_payload, 'companies': [], 'metal_series': []})

    if metal not in dict(MetalPrice.METAL_CHOICES):
        return Response({'error': f'Unknown metal symbol: {metal}'}, status=400)

    days = mc_days
    start_date = timezone.now().date() - timedelta(days=days)

    # One representative metal price per calendar day. Metals are scraped
    # twice daily so we collapse to the latest scrape of each day.
    metal_rows = MetalPrice.get_daily_series(metal, days=days)
    metal_by_date = {}
    metal_series_out = []
    base_metal_price = None
    for mr in metal_rows:
        day = mr.scraped_at.date()
        if day < start_date:
            continue
        price = float(mr.bid_price)
        metal_by_date[day] = price
        if base_metal_price is None and price > 0:
            base_metal_price = price
        metal_series_out.append({
            'date': day.isoformat(),
            'price': round(price, 2),
            'pct': round(
                (price - base_metal_price) / base_metal_price * 100, 2,
            ) if base_metal_price else 0,
        })

    metal_display = dict(MetalPrice.METAL_CHOICES).get(metal, metal)
    metal_unit = next(
        (mr.unit for mr in metal_rows if mr.unit), 'oz',
    )

    if len(metal_by_date) < 5:
        data = {
            **base_payload,
            'metal': {
                'symbol': metal,
                'name': metal_display,
                'unit': metal_unit,
            },
            'metal_series': metal_series_out,
            'companies': [],
            'days': days,
            'message': (
                f'Not enough {metal_display} price history in the window. '
                'Try a longer window.'
            ),
        }
        cache.set(cached_key, data, 600)
        return Response(data)

    # Daily metal returns indexed by date, used to compute correlations and
    # beta against each stock's overlapping return stream.
    metal_dates_sorted = sorted(metal_by_date.keys())
    metal_returns_by_date = {}
    for i in range(1, len(metal_dates_sorted)):
        prev_d = metal_dates_sorted[i - 1]
        cur_d = metal_dates_sorted[i]
        p0 = metal_by_date[prev_d]
        p1 = metal_by_date[cur_d]
        if p0 > 0:
            metal_returns_by_date[cur_d] = (p1 - p0) / p0

    companies_out = []
    # Stock return streams keyed by date — collected so we can build a
    # pairwise correlation matrix (stocks + metal) for the heatmap.
    stock_returns_map = {}

    for cid in company_ids:
        company = Company.objects.filter(id=cid, is_active=True).first()
        if not company:
            continue
        prices = list(
            StockPrice.objects.filter(
                company=company, date__gte=start_date,
            ).order_by('date')
        )
        if len(prices) < 5:
            companies_out.append({
                'company_id': cid,
                'company_slug': company.slug,
                'company_name': company.name,
                'ticker': company.ticker_symbol,
                'error': 'Not enough stock price history in this window.',
            })
            continue

        base_stock = float(prices[0].close_price)
        stock_series = []
        stock_returns_by_date = {}
        prev_close = None
        prev_date = None
        for p in prices:
            close = float(p.close_price)
            stock_series.append({
                'date': p.date.isoformat(),
                'close': round(close, 4),
                'pct': round(
                    (close - base_stock) / base_stock * 100, 2,
                ) if base_stock else 0,
            })
            if prev_close and prev_close > 0:
                stock_returns_by_date[p.date] = (close - prev_close) / prev_close
            prev_close = close
            prev_date = p.date

        # Inner-join stock & metal daily returns on shared dates. With
        # weekend / holiday gaps we generally get the trading-day subset.
        shared_dates = sorted(
            set(stock_returns_by_date) & set(metal_returns_by_date)
        )
        stock_rets = [stock_returns_by_date[d] for d in shared_dates]
        metal_rets = [metal_returns_by_date[d] for d in shared_dates]

        n_pairs = len(stock_rets)
        correlation = _pearson(stock_rets, metal_rets) if n_pairs >= 5 else None

        # Beta = Cov(stock, metal) / Var(metal). Captures sensitivity:
        # beta > 1 means the stock has historically amplified metal moves.
        beta = None
        if n_pairs >= 5:
            mm = sum(metal_rets) / n_pairs
            sm = sum(stock_rets) / n_pairs
            var_m = sum((m - mm) ** 2 for m in metal_rets) / n_pairs
            cov = sum(
                (s - sm) * (m - mm) for s, m in zip(stock_rets, metal_rets)
            ) / n_pairs
            beta = (cov / var_m) if var_m > 0 else None

        stock_vol = (
            statistics.pstdev(stock_rets) * 100 if n_pairs >= 2 else None
        )
        metal_vol = (
            statistics.pstdev(metal_rets) * 100 if n_pairs >= 2 else None
        )
        leverage = (
            round(stock_vol / metal_vol, 2)
            if stock_vol is not None and metal_vol and metal_vol > 0
            else None
        )

        # Two-tailed t-test on Pearson r: t = r * sqrt(n-2) / sqrt(1-r^2).
        # |t| > 1.96 ~= 95% confidence the correlation isn't zero.
        t_stat = None
        significant = False
        if correlation is not None and n_pairs > 2 and abs(correlation) < 1:
            t_stat = correlation * ((n_pairs - 2) ** 0.5) / (
                (1 - correlation ** 2) ** 0.5
            )
            significant = abs(t_stat) >= 1.96

        first, last = prices[0], prices[-1]
        end_close = float(last.close_price)

        companies_out.append({
            'company_id': cid,
            'company_slug': company.slug,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'currency': last.currency,
            'stock_series': stock_series,
            'start_date': first.date.isoformat(),
            'end_date': last.date.isoformat(),
            'start_price': round(base_stock, 4),
            'end_price': round(end_close, 4),
            'stock_pct_change': round(
                (end_close - base_stock) / base_stock * 100, 2,
            ) if base_stock else 0,
            'correlation': round(correlation, 3) if correlation is not None else None,
            'r_squared': round(correlation ** 2, 3) if correlation is not None else None,
            'beta': round(beta, 3) if beta is not None else None,
            'stock_volatility_pct': round(stock_vol, 2) if stock_vol is not None else None,
            'metal_volatility_pct': round(metal_vol, 2) if metal_vol is not None else None,
            'leverage_ratio': leverage,
            't_stat': round(t_stat, 2) if t_stat is not None else None,
            'significant': significant,
            'data_points': n_pairs,
        })
        stock_returns_map[cid] = stock_returns_by_date

    # Metal-window change for the summary header.
    metal_pct_change = None
    if len(metal_dates_sorted) >= 2:
        first_p = metal_by_date[metal_dates_sorted[0]]
        last_p = metal_by_date[metal_dates_sorted[-1]]
        if first_p > 0:
            metal_pct_change = round(
                (last_p - first_p) / first_p * 100, 2,
            )

    # Pairwise correlation matrix: every selected stock + the metal itself.
    # Ordered to match `companies_out` so the heatmap labels line up.
    heatmap_labels = []
    heatmap_ids = []
    for c in companies_out:
        if c.get('correlation') is None:
            continue
        heatmap_labels.append(c['ticker'] or c['company_name'])
        heatmap_ids.append(c['company_id'])
    heatmap_labels.append(metal_display)

    returns_lookup = {cid: stock_returns_map[cid] for cid in heatmap_ids}
    returns_lookup['__metal__'] = metal_returns_by_date
    matrix_keys = heatmap_ids + ['__metal__']

    heatmap = []
    for a in matrix_keys:
        row = []
        for b in matrix_keys:
            if a == b:
                row.append(1.0)
                continue
            shared = sorted(set(returns_lookup[a]) & set(returns_lookup[b]))
            if len(shared) < 5:
                row.append(None)
                continue
            xs = [returns_lookup[a][d] for d in shared]
            ys = [returns_lookup[b][d] for d in shared]
            r = _pearson(xs, ys)
            row.append(round(r, 3) if r is not None else None)
        heatmap.append(row)

    # Sort companies by |correlation| desc so the table leads with the
    # most-leveraged names; errors sink to the bottom.
    companies_out.sort(
        key=lambda c: abs(c['correlation']) if c.get('correlation') is not None else -1,
        reverse=True,
    )

    data = {
        **base_payload,
        'metal': {
            'symbol': metal,
            'name': metal_display,
            'unit': metal_unit,
            'pct_change': metal_pct_change,
            'volatility_pct': (
                round(statistics.pstdev(list(metal_returns_by_date.values())) * 100, 2)
                if len(metal_returns_by_date) >= 2 else None
            ),
        },
        'metal_series': metal_series_out,
        'companies': companies_out,
        'heatmap': {
            'labels': heatmap_labels,
            'matrix': heatmap,
        },
        'days': days,
    }
    cache.set(cached_key, data, 600)
    return Response(data)
