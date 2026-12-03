"""
Pure data-collection queries for the Friday weekly industry report.

No side effects. Each function takes a `week_ending` date (the Friday whose
close anchors the report) and returns JSON-serializable Python primitives so
the entire result can be frozen into `WeeklyIndustryReport.data_snapshot`.

Window convention: trailing 7 calendar days, (week_ending - 7d, week_ending],
inclusive of the anchor Friday.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from statistics import mean, median, pstdev
from typing import Any

from django.db.models import Avg, Count, Sum, Q
from django.utils import timezone

from core.reports.financial_filings import get_financial_filings
from core.reports.ga4 import EXCLUDED_COUNTRIES
from core.reports.insider_activity import get_insider_activity
from core.reports.scoring import dedupe_releases

from core.models import (
    Company,
    CommodityPrice,
    Document,
    Financing,
    MetalPrice,
    NewsArticle,
    NewsRelease,
    Project,
    StockPrice,
)

logger = logging.getLogger(__name__)

WEEK_DAYS = 7
WINDOW_TOLERANCE_DAYS = 4  # accept latest StockPrice within this many days of anchor

# Filter knobs for stock movers — recommended defaults from the design doc.
MIN_ABS_RETURN_PCT = 5.0
MIN_AVG_WEEKLY_DOLLAR_VOLUME_CAD = 50_000

# Document types treated as "new technical reports" in the report. PEAs were
# excluded until 2026-09-22 although 22 sat in the table.
TECHNICAL_REPORT_TYPES = ('ni43101', 'pea')

# Sparkline length for the metals section (trading days).
METAL_SERIES_POINTS = 22

# Metal quote that stands in for each commodity cohort.
COHORT_METAL = {
    'gold': 'XAU', 'silver': 'XAG', 'copper': 'CU', 'uranium': 'U',
    'lithium': 'LI', 'nickel': 'NI', 'cobalt': 'CO', 'ree': 'REE',
    'rare_earths': 'REE', 'pgm': 'XPT', 'platinum': 'XPT', 'palladium': 'XPD',
}
MIN_COHORT_SIZE = 5

# Financing amounts are in the issuer's own currency despite the
# amount_raised_usd column name (see Financing): CAD for TSX/TSX-V/CSE, which
# is nearly every row. The weekly catalyst labelled them '$' from the USD-named
# field.
LISTING_CURRENCY = {
    'tsx': 'CAD', 'tsxv': 'CAD', 'cse': 'CAD', 'asx': 'AUD', 'aim': 'GBP',
    'nyse': 'USD', 'nyse_american': 'USD', 'nasdaq': 'USD', 'otc': 'USD',
}

# Releases shown with each top mover (every type, not just is_material).
MAX_RELEASES_PER_MOVER = 8

# Baseline days with a traded volume needed before a volume multiple is shown.
MIN_VOLUME_BASE_DAYS = 5


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def get_week_window(week_ending: date) -> tuple[date, date]:
    """Return (start, end) inclusive dates for the report window."""
    return week_ending - timedelta(days=WEEK_DAYS), week_ending


def _aware_dt(d: date, end_of_day: bool = False) -> datetime:
    """Convert a date to an aware datetime at the project timezone boundary."""
    t = time.max if end_of_day else time.min
    return timezone.make_aware(datetime.combine(d, t))


def _d(value) -> float | None:
    """Decimal/None -> float/None, JSON-safe."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return value


def _pct_change(start: Decimal | float | None, end: Decimal | float | None) -> float | None:
    if start in (None, 0) or end is None:
        return None
    start_f, end_f = float(start), float(end)
    if start_f == 0:
        return None
    return (end_f - start_f) / start_f * 100.0


def _zscore(value: float, population: list[float]) -> float | None:
    """Population Z-score; returns None if cohort too small or zero stdev."""
    if len(population) < 3:
        return None
    sd = pstdev(population)
    if sd == 0:
        return None
    return (value - mean(population)) / sd


# ---------------------------------------------------------------------------
# stock movers
# ---------------------------------------------------------------------------

def _latest_price_on_or_before(company_id: int, anchor: date) -> StockPrice | None:
    """Most recent StockPrice for company on or before anchor, within tolerance."""
    cutoff = anchor - timedelta(days=WINDOW_TOLERANCE_DAYS)
    return (
        StockPrice.objects
        .filter(company_id=company_id, date__lte=anchor, date__gte=cutoff)
        .order_by('-date')
        .first()
    )


def _market_price_at(company: Company | None, week_ending: date) -> float | None:
    """The stock's close at the window end, so a report rebuilt for a past
    week measures deal prices against that week's market, not today's.
    Falls back to Company.current_price when no close is within tolerance."""
    if company is None:
        return None
    px = _latest_price_on_or_before(company.id, week_ending)
    if px and px.close_price is not None:
        return _d(px.close_price)
    return _d(company.current_price)


def _avg_weekly_dollar_volume(company_id: int, week_ending: date) -> float:
    """Average daily $-volume * 5 over the trailing week."""
    start, end = get_week_window(week_ending)
    rows = StockPrice.objects.filter(
        company_id=company_id, date__gt=start, date__lte=end,
    ).values_list('close_price', 'volume')
    if not rows:
        return 0.0
    daily = [float(p) * int(v or 0) for p, v in rows if p is not None]
    if not daily:
        return 0.0
    return mean(daily) * 5


def get_stock_movers(
    week_ending: date,
    min_abs_return_pct: float = MIN_ABS_RETURN_PCT,
    min_avg_weekly_dollar_volume: float = MIN_AVG_WEEKLY_DOLLAR_VOLUME_CAD,
) -> list[dict[str, Any]]:
    """
    Compute weekly returns for every company with StockPrice in the window,
    apply liquidity + absolute-move floors, then annotate each row with a
    sector-relative Z-score (within the company's primary_commodity cohort).

    Cohort is taken from the company's flagship project (or first active
    project) primary_commodity. Companies with no project commodity fall into
    cohort 'other' and skip Z-scoring.
    """
    start, end = get_week_window(week_ending)

    candidate_company_ids = set(
        StockPrice.objects
        .filter(date__gt=start, date__lte=end)
        .values_list('company_id', flat=True)
        .distinct()
    )

    # Pre-load primary commodities per company (flagship preferred, then first active).
    commodity_by_company: dict[int, str] = {}
    proj_qs = Project.objects.filter(
        company_id__in=candidate_company_ids, is_active=True,
    ).order_by('company_id', '-is_flagship', 'id').values_list(
        'company_id', 'primary_commodity',
    )
    for company_id, commodity in proj_qs:
        commodity_by_company.setdefault(company_id, commodity or 'other')

    companies = {
        c.id: c for c in Company.objects.filter(id__in=candidate_company_ids)
    }

    raw: list[dict[str, Any]] = []
    for company_id in candidate_company_ids:
        company = companies.get(company_id)
        if not company:
            continue

        start_price = _latest_price_on_or_before(company_id, start)
        end_price = _latest_price_on_or_before(company_id, end)
        if not start_price or not end_price:
            continue

        ret_pct = _pct_change(start_price.close_price, end_price.close_price)
        if ret_pct is None or abs(ret_pct) < min_abs_return_pct:
            continue

        avg_dvol = _avg_weekly_dollar_volume(company_id, week_ending)
        if avg_dvol < min_avg_weekly_dollar_volume:
            continue

        raw.append({
            'company_id': company.id,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'exchange': company.exchange,
            'primary_commodity': commodity_by_company.get(company_id, 'other'),
            'start_date': start_price.date.isoformat(),
            'start_close': _d(start_price.close_price),
            'end_date': end_price.date.isoformat(),
            'end_close': _d(end_price.close_price),
            'weekly_return_pct': round(ret_pct, 2),
            'avg_weekly_dollar_volume_cad': round(avg_dvol, 2),
            'market_cap_usd': _d(company.market_cap_usd),
            'currency': end_price.currency,
        })

    # Sector-relative Z-scores
    by_cohort: dict[str, list[float]] = defaultdict(list)
    for row in raw:
        by_cohort[row['primary_commodity']].append(row['weekly_return_pct'])

    for row in raw:
        cohort_returns = by_cohort[row['primary_commodity']]
        z = _zscore(row['weekly_return_pct'], cohort_returns)
        row['sector_zscore'] = round(z, 2) if z is not None else None

    raw.sort(key=lambda r: abs(r['weekly_return_pct']), reverse=True)
    return raw


# ---------------------------------------------------------------------------
# metal prices
# ---------------------------------------------------------------------------

def get_metal_changes(week_ending: date) -> list[dict[str, Any]]:
    """
    For each tracked metal: latest price, WoW change, and a 4-week trend
    direction ('up', 'down', 'flat') based on linear sign of the daily series.
    """
    # get_daily_series is anchored to now, not to week_ending, so a report
    # rebuilt for an older week (refresh_weekly_report_sections) must reach
    # back far enough to cover that week's 35-day lookback.
    lookback_days = max(0, (date.today() - week_ending).days) + 35

    out: list[dict[str, Any]] = []
    for metal_code, metal_label in MetalPrice.METAL_CHOICES:
        daily = MetalPrice.get_daily_series(metal_code, days=lookback_days)
        if not daily:
            continue

        # Anchor: last quote on/before week_ending
        in_window = [p for p in daily if p.day <= week_ending]
        if not in_window:
            continue
        end_q = in_window[-1]

        # Prior week: last quote on/before week_ending - 7d
        prior_cutoff = week_ending - timedelta(days=WEEK_DAYS)
        prior = [p for p in in_window if p.day <= prior_cutoff]
        start_q = prior[-1] if prior else None

        wow_pct = (
            _pct_change(start_q.bid_price, end_q.bid_price) if start_q else None
        )

        # 4-week trend: compare first vs last in last 28 days
        four_weeks = [p for p in in_window if p.day >= week_ending - timedelta(days=28)]
        if len(four_weeks) >= 2:
            trend_pct = _pct_change(four_weeks[0].bid_price, four_weeks[-1].bid_price) or 0
        else:
            trend_pct = 0
        if trend_pct > 1.0:
            trend = 'up'
        elif trend_pct < -1.0:
            trend = 'down'
        else:
            trend = 'flat'

        out.append({
            'metal': metal_code,
            'label': metal_label,
            'unit': end_q.unit,
            'end_price': _d(end_q.bid_price),
            'end_date': end_q.day.isoformat(),
            'start_price': _d(start_q.bid_price) if start_q else None,
            'wow_change_pct': round(wow_pct, 2) if wow_pct is not None else None,
            'trend_4w': trend,
            'trend_4w_pct': round(trend_pct, 2),
            # Daily closes for a sparkline, oldest first.
            'series': [
                {'d': p.day.isoformat(), 'p': _d(p.bid_price)}
                for p in in_window[-METAL_SERIES_POINTS:]
            ],
        })
    return out


def get_gold_silver_ratio(metals: list[dict[str, Any]]) -> dict[str, Any]:
    gold = next((m for m in metals if m['metal'] == 'XAU'), None)
    silver = next((m for m in metals if m['metal'] == 'XAG'), None)
    if not gold or not silver or not gold.get('end_price') or not silver.get('end_price'):
        return {'now': None, 'prev': None}
    prev = None
    if gold.get('start_price') and silver.get('start_price'):
        prev = round(gold['start_price'] / silver['start_price'], 1)
    return {'now': round(gold['end_price'] / silver['end_price'], 1), 'prev': prev}


# ---------------------------------------------------------------------------
# financings
# ---------------------------------------------------------------------------

def get_financings_in_window(week_ending: date) -> dict[str, Any]:
    """
    Financings announced in the window. Aggregates by financing_type and by
    primary_commodity (joined through the company's flagship project).
    Excludes soft-deleted records.
    """
    start, end = get_week_window(week_ending)
    qs = (
        Financing.objects
        .filter(announced_date__gt=start, announced_date__lte=end, is_deleted=False)
        .select_related('company', 'source_news_flag__news_release')
        .prefetch_related('structures')
        .defer('source_news_flag__news_release__search_vector')
        .order_by('-amount_raised_usd')
    )

    company_ids = {f.company_id for f in qs}
    commodity_by_company: dict[int, str] = {}
    if company_ids:
        proj_qs = Project.objects.filter(
            company_id__in=company_ids, is_active=True,
        ).order_by('company_id', '-is_flagship', 'id').values_list(
            'company_id', 'primary_commodity',
        )
        for company_id, commodity in proj_qs:
            commodity_by_company.setdefault(company_id, commodity or 'other')

    items: list[dict[str, Any]] = []
    by_type: Counter = Counter()
    by_type_amount: defaultdict = defaultdict(float)
    by_commodity: Counter = Counter()
    by_commodity_amount: defaultdict = defaultdict(float)
    total = 0.0

    with_warrants = 0
    for f in qs:
        amount = float(f.amount_raised_usd or 0)
        commodity = commodity_by_company.get(f.company_id, 'other')
        c = f.company
        pps = _d(f.price_per_share)
        current = _market_price_at(c, week_ending)
        shares_out = c.shares_outstanding if c else None
        # The release the round was recorded from. announced_date is when the
        # round was keyed in: GWM's gloss said 09-23 for a 09-22 release.
        flag = f.source_news_flag
        release = getattr(flag, 'news_release', None) if flag else None
        # Every class of security the round sold (Financing.securities_issued):
        # the flat column is the first class alone, which understated the
        # dilution of a units-plus-flow-through round until 2026-11-27.
        issued = f.securities_issued
        items.append({
            'financing_id': f.id,
            'company_id': f.company_id,
            'company_name': c.name if c else '',
            'ticker': c.ticker_symbol if c else '',
            'financing_type': f.financing_type,
            'status': f.status,
            'announced_date': f.announced_date.isoformat(),
            'release_date': release.release_date.isoformat() if release else None,
            'is_life': bool(f.is_life),
            # Native currency of amount_raised_usd (the column name is wrong).
            'currency': LISTING_CURRENCY.get((c.exchange if c else '') or '', 'CAD'),
            'amount_raised_usd': amount,
            'lead_agent': f.lead_agent,
            'press_release_url': f.press_release_url,
            'primary_commodity': commodity,
            # Deal terms (populated on 346 of 347 financings as of 2026-09-22).
            'slug': c.slug if c else '',
            'exchange': c.exchange if c else '',
            'market_cap_usd': _d(c.market_cap_usd) if c else None,
            'price_per_share': pps,
            'current_price': current,
            'discount_pct': round((pps / current - 1) * 100, 1) if pps and current else None,
            'shares_issued': issued,
            'shares_outstanding': shares_out,
            'dilution_pct': (
                round(issued / shares_out * 100, 1)
                if issued and shares_out else None
            ),
            'has_warrants': bool(f.has_warrants),
            'warrant_strike': _d(f.warrant_strike_price),
            'warrant_expiry': f.warrant_expiry_date.isoformat() if f.warrant_expiry_date else None,
            'closing_date': f.closing_date.isoformat() if f.closing_date else None,
        })
        total += amount
        with_warrants += 1 if f.has_warrants else 0
        by_type[f.financing_type] += 1
        by_type_amount[f.financing_type] += amount
        by_commodity[commodity] += 1
        by_commodity_amount[commodity] += amount

    # Four-week baseline and dollar share by commodity, this week vs prior four.
    prior4 = Financing.objects.filter(
        is_deleted=False,
        announced_date__gt=start - timedelta(days=28), announced_date__lte=start,
    )
    prior4_count = prior4.count()
    prior4_amount = float(prior4.aggregate(s=Sum('amount_raised_usd'))['s'] or 0)

    def _share(rows) -> dict[str, float]:
        totals: defaultdict = defaultdict(float)
        for company_id, amount_ in rows:
            totals[commodity_by_company.get(company_id) or 'other'] += float(amount_ or 0)
        grand = sum(totals.values()) or 1.0
        return {
            k: round(v / grand * 100, 1)
            for k, v in sorted(totals.items(), key=lambda kv: -kv[1])
        }

    prior4_company_ids = set(prior4.values_list('company_id', flat=True)) - set(commodity_by_company)
    if prior4_company_ids:
        for company_id, commodity in Project.objects.filter(
            company_id__in=prior4_company_ids, is_active=True,
        ).order_by('company_id', '-is_flagship', 'id').values_list('company_id', 'primary_commodity'):
            commodity_by_company.setdefault(company_id, commodity or 'other')
    commodity_share = {
        'this_week': _share((i['company_id'], i['amount_raised_usd']) for i in items),
        'prior4': _share(prior4.values_list('company_id', 'amount_raised_usd')),
    }

    # Pending-review count: NewsReleaseFlags awaiting review in the window
    # (proxy for financings likely undercounted because superuser is behind).
    from core.models import NewsReleaseFlag  # local import avoids circular
    pending_review = NewsReleaseFlag.objects.filter(
        status='pending',
        news_release__release_date__gt=start,
        news_release__release_date__lte=end,
    ).count()

    return {
        'count': len(items),
        'total_amount_usd': round(total, 2),
        'pending_review_flag_count': pending_review,
        'with_warrants': with_warrants,
        'avg_deal_usd': round(total / len(items)) if items else 0,
        'prior4': {
            'count_weekly_avg': round(prior4_count / 4, 1),
            'amount_weekly_avg': round(prior4_amount / 4),
        },
        'commodity_share': commodity_share,
        'items': items,
        'by_type': [
            {'type': t, 'count': by_type[t], 'amount_usd': round(by_type_amount[t], 2)}
            for t in by_type
        ],
        'by_commodity': [
            {'commodity': c, 'count': by_commodity[c], 'amount_usd': round(by_commodity_amount[c], 2)}
            for c in by_commodity
        ],
    }


# ---------------------------------------------------------------------------
# new technical reports (43-101, PEA, PFS, DFS)
# ---------------------------------------------------------------------------

def get_new_technical_reports(week_ending: date) -> list[dict[str, Any]]:
    """
    Documents of technical-report type with document_date in the window.
    Annotates each with company, project, and any linked EconomicStudy economics
    (NPV5, IRR, AISC, mine life) if a study was created for the same project.
    """
    start, end = get_week_window(week_ending)
    docs = (
        Document.objects
        .filter(document_type__in=TECHNICAL_REPORT_TYPES,
                document_date__gt=start, document_date__lte=end)
        .select_related('company', 'project')
        .order_by('-document_date')
    )

    out: list[dict[str, Any]] = []
    for doc in docs:
        economics = None
        if doc.project_id:
            study = (
                doc.project.economic_studies
                .filter(release_date__gte=start - timedelta(days=14))
                .order_by('-release_date')
                .first()
            )
            if study:
                economics = {
                    'study_type': study.study_type,
                    # The currency of the NPV and capex below ('' when not
                    # recorded, read as US$); since 2026-11-29.
                    'currency': study.currency,
                    'npv_5_usd_millions': _d(study.npv_5_usd),
                    'irr_percent': _d(study.irr_percent),
                    'aisc_per_oz': _d(study.aisc_per_oz),
                    'mine_life_years': _d(study.mine_life_years),
                    'initial_capex_usd_millions': _d(study.initial_capex_usd),
                    'gold_price_assumption': _d(study.gold_price_assumption),
                }
        out.append({
            'document_id': doc.id,
            'company_id': doc.company_id,
            'company_name': doc.company.name if doc.company else '',
            'ticker': doc.company.ticker_symbol if doc.company else '',
            'project_id': doc.project_id,
            'project_name': doc.project.name if doc.project else '',
            'title': doc.title,
            'document_type': doc.document_type,
            'document_date': doc.document_date.isoformat(),
            'file_url': doc.file_url,
            'economics': economics,
        })
    return out


# ---------------------------------------------------------------------------
# material press releases
# ---------------------------------------------------------------------------

def get_material_releases(week_ending: date) -> list[dict[str, Any]]:
    """All NewsRelease rows with is_material=True in the window."""
    start, end = get_week_window(week_ending)
    releases = (
        NewsRelease.objects
        .filter(NewsRelease.shown_q(), release_date__gt=start, release_date__lte=end, is_material=True)
        .select_related('company', 'project')
        .order_by('-release_date')
    )
    return [
        {
            'release_id': r.id,
            'company_id': r.company_id,
            'company_name': r.company.name if r.company else '',
            'ticker': r.company.ticker_symbol if r.company else '',
            'project_name': r.project.name if r.project else '',
            'title': r.title,
            'release_type': r.release_type,
            'release_date': r.release_date.isoformat(),
            'url': r.url,
            'summary': r.summary,
        }
        for r in releases
    ]


# ---------------------------------------------------------------------------
# every release of each top mover, with the price reaction around it
#
# The catalyst pick reads material_releases only, so a real catalyst typed
# 'other' or 'corporate' was never seen: 39 of 95 published top developments
# had no catalyst, and of the 15 of those with a non-material release in the
# window, 8-10 were real (VLI +50% on 'Vision Lithium Options Red Brook
# Property to Osisko Metals', typed 'other'; FF +36.4%, TEX +122%, SAM -12.5%).
# The narrative then printed "no material release in window - move appears
# technical". These lists let the gloss name what coincided with a move.
# ---------------------------------------------------------------------------

def _price_reaction(series: list[tuple[date, float]], release_day: date) -> dict[str, Any]:
    """Close-to-close change on the first trading day on/after a release and on
    the session after it (a release after the close shows up the next day).
    Release dates carry no time of day, so both are given."""
    idx = next((i for i, (d_, _) in enumerate(series) if d_ >= release_day), None)
    out: dict[str, Any] = {'first_trading_day': None, 'day_return_pct': None, 'next_day_return_pct': None}
    if idx is None:
        return out
    out['first_trading_day'] = series[idx][0].isoformat()
    if idx > 0:
        ch = _pct_change(series[idx - 1][1], series[idx][1])
        out['day_return_pct'] = round(ch, 2) if ch is not None else None
    if idx + 1 < len(series):
        ch = _pct_change(series[idx][1], series[idx + 1][1])
        out['next_day_return_pct'] = round(ch, 2) if ch is not None else None
    return out


def get_mover_releases(week_ending: date, company_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """
    Every release (all types) of the given companies dated from the window's
    opening Friday through its closing Friday, deduplicated, newest first,
    each with the share-price change around it.

    The opening Friday is included although the rest of the report counts
    from the day after it: a release after that Friday's close moves the
    week, and dropping it credited the next week instead. Such rows carry
    `on_opening_day` so the reader knows it counts only if issued after the
    close. The same ambiguity applies to a closing-Friday release issued
    after the close; the price reaction shows which it was.
    """
    if not company_ids:
        return {}
    start, end = get_week_window(week_ending)
    rows = (
        NewsRelease.objects
        .filter(NewsRelease.shown_q(), company_id__in=company_ids, release_date__gte=start, release_date__lte=end)
        .order_by('company_id', '-release_date', 'id')
        .values('id', 'company_id', 'title', 'release_type', 'release_date', 'url', 'is_material')
    )
    type_label = dict(NewsRelease.RELEASE_TYPES)

    series: dict[int, list[tuple[date, float]]] = defaultdict(list)
    for company_id, day, close in (
        StockPrice.objects
        .filter(company_id__in=company_ids,
                date__gte=start - timedelta(days=WINDOW_TOLERANCE_DAYS),
                date__lte=end + timedelta(days=WINDOW_TOLERANCE_DAYS))
        .order_by('company_id', 'date')
        .values_list('company_id', 'date', 'close_price')
    ):
        if close is not None:
            series[company_id].append((day, float(close)))

    by_company: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_company[r['company_id']].append({
            'release_id': r['id'],
            'title': r['title'],
            'release_type': r['release_type'],
            'type_label': type_label.get(r['release_type'], 'Other'),
            'is_material': r['is_material'],
            'release_date': r['release_date'].isoformat(),
            'url': r['url'],
            'on_opening_day': r['release_date'] == start,
            **_price_reaction(series.get(r['company_id'], []), r['release_date']),
        })
    return {
        company_id: dedupe_releases(items)[:MAX_RELEASES_PER_MOVER]
        for company_id, items in by_company.items()
    }


# ---------------------------------------------------------------------------
# emerging themes from industry news
# ---------------------------------------------------------------------------

_STOPWORDS = frozenset("""
a an and are as at be by for from has have he her his i in is it its of on or
that the this to was we were will with you your they them their not but if so
about into over after before more most some all any new news update report
results says said per via vs amid amid amid year week day month
january february march april may june july august september october november
december
""".split())

_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{2,}")

# Northern Miner cards glue the category list to the date
# ('Stock Markets/InvestingSeptember 22, 2026'), which made one new token a
# month: 'investingseptember' was a published theme. Split the glue, and the
# month names themselves are stopwords (each is "new" against the prior four
# weeks every month).
_MONTH_GLUE_RE = re.compile(
    r'(?<=[a-z])(?=(?:January|February|March|April|May|June|July|August|'
    r'September|October|November|December)\b)'
)


def _tokens(text: str) -> list[str]:
    text = _MONTH_GLUE_RE.sub(' ', text or '')
    return [t.lower() for t in _TOKEN_RE.findall(text) if t.lower() not in _STOPWORDS]


def get_emerging_themes(week_ending: date, top_n: int = 10) -> list[dict[str, Any]]:
    """
    Token frequency in this week's NewsArticle titles+summaries vs the prior
    4 weeks. Returns tokens whose ratio is >= 1.5x (and appear at least 3
    times this week). Rough but effective signal for emerging themes.
    """
    start, end = get_week_window(week_ending)
    prior_start = end - timedelta(days=WEEK_DAYS + 28)
    prior_end = start  # exclusive of current window start

    # Start AFTER the end of the `start` day, matching the date__gt=start
    # convention every other collector uses. Starting at midnight made this
    # an 8-day window and double-counted the start day (it is also the last
    # day of the prior baseline window below).
    # Visible articles only: hidden ones are sponsored content and podcasts,
    # and 'sponsored' itself was a published theme.
    this_week = NewsArticle.objects.filter(
        is_visible=True,
        published_at__gt=_aware_dt(start, end_of_day=True),
        published_at__lte=_aware_dt(end, end_of_day=True),
    ).values_list('title', 'summary')

    prior = NewsArticle.objects.filter(
        is_visible=True,
        published_at__gt=_aware_dt(prior_start),
        published_at__lte=_aware_dt(prior_end, end_of_day=True),
    ).values_list('title', 'summary')

    cur_counts: Counter = Counter()
    for title, summary in this_week:
        cur_counts.update(_tokens(f"{title} {summary or ''}"))

    prior_counts: Counter = Counter()
    for title, summary in prior:
        prior_counts.update(_tokens(f"{title} {summary or ''}"))

    # Per-week rate baseline (prior covers 4 weeks)
    candidates = []
    for token, n in cur_counts.most_common(200):
        if n < 3:
            continue
        prior_rate = prior_counts.get(token, 0) / 4.0
        if prior_rate == 0:
            ratio = float('inf') if n >= 3 else 0
        else:
            ratio = n / prior_rate
        if ratio >= 1.5:
            candidates.append({
                'token': token,
                'count_this_week': n,
                'avg_count_prior_4w': round(prior_rate, 2),
                'ratio': round(ratio, 2) if ratio != float('inf') else None,
                'is_new': prior_counts.get(token, 0) == 0,
            })

    candidates.sort(
        key=lambda r: (r['is_new'], r['count_this_week']),
        reverse=True,
    )
    return candidates[:top_n]


# ---------------------------------------------------------------------------
# GA4 engagement — stub
# ---------------------------------------------------------------------------

def get_ga4_top_companies(week_ending: date, top_n: int = 20) -> list[dict[str, Any]]:
    """
    The most-engaged company pages over the report window (ga4.RANK_METRIC),
    via the GA4 Data API.
    Returns [] when GA4 env vars are absent or any error occurs — the report
    must render cleanly without this data.
    """
    from core.reports.ga4 import fetch_top_company_pageviews
    start, end = get_week_window(week_ending)
    return fetch_top_company_pageviews(start, end, top_n=top_n)


# ---------------------------------------------------------------------------
# breadth and commodity cohorts (added 2026-09-22)
#
# The mover list only ever showed the five biggest moves; nothing said
# whether juniors as a group were up or down, or how gold juniors did
# against copper juniors. This computes every company's weekly return in
# one query and groups by the flagship project's commodity.
# ---------------------------------------------------------------------------

def _flagship_commodity_map(company_ids: set[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    for company_id, commodity in Project.objects.filter(
        company_id__in=company_ids, is_active=True,
    ).order_by('company_id', '-is_flagship', 'id').values_list('company_id', 'primary_commodity'):
        out.setdefault(company_id, commodity or 'other')
    return out


def _summarize_returns(rets: list[float]) -> dict[str, Any]:
    if not rets:
        return {'n': 0, 'up': 0, 'down': 0, 'flat': 0, 'pct_up': None, 'median': None}
    up = sum(1 for r in rets if r > 0)
    down = sum(1 for r in rets if r < 0)
    return {
        'n': len(rets), 'up': up, 'down': down, 'flat': len(rets) - up - down,
        'pct_up': round(100.0 * up / len(rets), 1),
        'median': round(median(rets), 2),
    }


def get_breadth(week_ending: date) -> dict[str, Any]:
    """
    Weekly return for every company with a close at both ends of the window,
    with a volume multiple against the trailing 20 trading days, then rolled
    up overall, by exchange and by commodity cohort.

    Returns {'summary', 'by_exchange', 'cohorts', 'returns'} where 'returns'
    maps company_id -> {'ret', 'vol_multiple'} for enriching other sections.
    """
    start, end = get_week_window(week_ending)
    tol = timedelta(days=WINDOW_TOLERANCE_DAYS)
    base_start = start - timedelta(days=28)

    by_company: dict[int, list[tuple[date, Decimal | None, int | None, str]]] = defaultdict(list)
    for company_id, day, close, volume, currency in (
        StockPrice.objects
        .filter(date__gt=base_start - tol, date__lte=end)
        .order_by('company_id', 'date')
        .values_list('company_id', 'date', 'close_price', 'volume', 'currency')
    ):
        by_company[company_id].append((day, close, volume, currency))

    companies = {
        c.id: c for c in Company.objects.filter(id__in=by_company.keys(), is_deleted=False)
    }
    commodity_by_company = _flagship_commodity_map(set(companies))

    rows: list[dict[str, Any]] = []
    for company_id, series in by_company.items():
        c = companies.get(company_id)
        if not c:
            continue
        start_px = next((p for d_, p, _, _ in reversed(series) if d_ <= start and d_ >= start - tol and p is not None), None)
        end_px = next((p for d_, p, _, _ in reversed(series) if d_ <= end and d_ >= end - tol and p is not None), None)
        ret = _pct_change(start_px, end_px)
        if ret is None:
            continue
        # Days with a traded volume only, and at least MIN_VOLUME_BASE_DAYS of
        # them in the baseline. Until 2026-09-28 every Stockwatch volume was
        # the ask size; reset_stockwatch_volume zeroes those rows, and zeros
        # averaged in would have inflated the multiple for four weeks.
        wk_vols = [v for d_, _, v, _ in series if start < d_ <= end and v]
        base_vols = [v for d_, _, v, _ in series if base_start < d_ <= start and v]
        wv = mean(wk_vols) if wk_vols else 0
        bv = mean(base_vols) if len(base_vols) >= MIN_VOLUME_BASE_DAYS else 0
        rows.append({
            'company_id': company_id,
            'name': c.name,
            'ticker': c.ticker_symbol,
            'slug': c.slug,
            'exchange': c.exchange or 'other',
            'commodity': commodity_by_company.get(company_id, 'other'),
            'ret': round(ret, 2),
            'vol_multiple': round(wv / bv, 2) if bv else None,
        })

    by_exchange: dict[str, list[float]] = defaultdict(list)
    by_cohort: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_exchange[r['exchange']].append(r['ret'])
        by_cohort[r['commodity']].append(r)

    cohorts = []
    for commodity, members in by_cohort.items():
        if len(members) < MIN_COHORT_SIZE or commodity in ('other', ''):
            continue
        best = max(members, key=lambda r: r['ret'])
        worst = min(members, key=lambda r: r['ret'])
        pick = lambda r: {k: r[k] for k in ('company_id', 'name', 'ticker', 'slug', 'ret')}  # noqa: E731
        cohorts.append({
            'commodity': commodity,
            **_summarize_returns([r['ret'] for r in members]),
            'best': pick(best),
            'worst': pick(worst),
            'metal': COHORT_METAL.get(commodity),
        })
    cohorts.sort(key=lambda c_: -c_['n'])

    return {
        'summary': _summarize_returns([r['ret'] for r in rows]),
        'by_exchange': {
            ex: _summarize_returns(rets) for ex, rets in by_exchange.items()
            if len(rets) >= MIN_COHORT_SIZE
        },
        'cohorts': cohorts,
        'returns': {
            str(r['company_id']): {'ret': r['ret'], 'vol_multiple': r['vol_multiple']}
            for r in rows
        },
    }


# ---------------------------------------------------------------------------
# forward calendar: closings, warrant expiries, technical reports due
# ---------------------------------------------------------------------------

def get_open_financings(week_ending: date) -> dict[str, Any]:
    """Rounds still open, split into those closing on/after the anchor and
    the stale ones past their closing date (or without one)."""
    items, stale = [], 0
    qs = (
        Financing.objects
        .filter(is_deleted=False, status__in=['announced', 'closing'])
        .select_related('company')
        .order_by('closing_date')
    )
    for f in qs:
        if not f.closing_date or f.closing_date < week_ending:
            stale += 1
            continue
        c = f.company
        pps = _d(f.price_per_share)
        current = _market_price_at(c, week_ending)
        items.append({
            'financing_id': f.id,
            'company_id': f.company_id,
            'company_name': c.name,
            'ticker': c.ticker_symbol,
            'slug': c.slug,
            'financing_type': f.financing_type,
            'amount_usd': _d(f.amount_raised_usd),
            'price_per_share': pps,
            'current_price': current,
            'discount_pct': round((pps / current - 1) * 100, 1) if pps and current else None,
            'closing_date': f.closing_date.isoformat(),
            'announced_date': f.announced_date.isoformat(),
            'has_warrants': bool(f.has_warrants),
            'warrant_strike': _d(f.warrant_strike_price),
            'press_release_url': f.press_release_url,
        })
    return {'items': items, 'stale_count': stale}


def get_warrant_radar(week_ending: date, horizon_days: int = 90) -> dict[str, Any]:
    """Warrant tranches expiring within the horizon, strike against the
    current price, read as the Warrant Radar reads them: one tranche per unit
    class of a round (`core.views.warrant_radar._warrant_classes`), each with
    its own warrants per unit, strike and expiry, the radar's assumed half a
    warrant only where no ratio is on file, and a round whose units contradict
    its amount and price left out as a parse error (`_units_look_sane`).
    Proceeds are what full exercise would bring, in the strike's currency.

    Until 2026-11-28 the section assumed one warrant per unit at the round's
    first strike and called the proceeds a ceiling, while the radar read 79
    of the 302 live unit classes at half a warrant. Reports stored before
    then carry `shares_issued` / `max_proceeds_usd` in their items; the page
    reads both shapes."""
    from core.views.warrant_radar import (
        DEFAULT_WARRANT_COVERAGE, _units_look_sane, _warrant_classes,
    )
    horizon_end = week_ending + timedelta(days=horizon_days)
    qs = (
        Financing.objects
        .filter(is_deleted=False, has_warrants=True,
                warrant_strike_price__isnull=False,
                warrant_expiry_date__gte=week_ending)
        .select_related('company')
        .prefetch_related('structures')
    )
    items, outstanding, excluded = [], 0, 0
    for f in qs:
        if not _units_look_sane(f):
            excluded += 1
            continue
        classes = [
            row for row in _warrant_classes(f, DEFAULT_WARRANT_COVERAGE, week_ending)
            if row[4] is not None and row[5] is not None and row[5] >= week_ending
        ]
        outstanding += len(classes)
        due = [row for row in classes if row[5] <= horizon_end]
        if not due:
            continue
        c = f.company
        current = _market_price_at(c, week_ending)
        for key, units, ratio, ratio_on_file, strike_value, expiry in due:
            strike = _d(strike_value)
            warrants = int(units * ratio)
            items.append({
                'financing_id': f.id,
                'tranche_key': key,
                'company_id': f.company_id,
                'company_name': c.name,
                'ticker': c.ticker_symbol,
                'slug': c.slug,
                'expiry': expiry.isoformat(),
                'strike': strike,
                'current_price': current,
                'moneyness_pct': round((current / strike - 1) * 100, 1) if current and strike else None,
                'units_issued': units,
                'warrants_per_unit': ratio,
                'ratio_on_file': ratio_on_file,
                'est_warrants': warrants,
                'est_proceeds': round(warrants * strike) if warrants and strike else None,
                'financing_type': f.financing_type,
                'announced_date': f.announced_date.isoformat(),
            })
    items.sort(key=lambda i: (i['expiry'], i['company_name'], i['tranche_key']))
    return {
        'items': items,
        'outstanding_count': outstanding,
        'excluded_implausible': excluded,
        'assumed_coverage': DEFAULT_WARRANT_COVERAGE,
    }


def get_reports_due(week_ending: date) -> list[dict[str, Any]]:
    """Technical reports the report-hunt pipeline expects to be filed on or
    after the anchor (NI 43-101 s.4.2: 45 days from announcing results).

    Only flags still open, plus those already submitted for processing (shown
    as queued). The filter used to read hunt_status alone, and review status
    lives in another field: on 2026-09-28, 30 of the 54 rows were flags a
    reviewer had dismissed as not a technical report, listed publicly as
    reports due.
    """
    from django.db.models import Q

    from core.models import NewsReportFlag  # local import avoids circular
    out = []
    qs = (
        NewsReportFlag.objects
        .filter(expected_filing_by__gte=week_ending)
        .filter(Q(status='pending',
                  hunt_status__in=['pending', 'not_found', 'found', 'auto_queued',
                                   'awaiting_approval', 'approved'])
                | Q(status='reviewed_processed'))
        .select_related('news_release', 'news_release__company')
        .defer('news_release__search_vector')
        .order_by('expected_filing_by')
    )
    for flag in qs:
        nr = flag.news_release
        c = nr.company
        # A submitted flag is queued however it got there: a reviewer's
        # submission keeps whatever hunt_status the hunt last left, and
        # 'not_found' or 'exhausted' would read as "not yet filed".
        hunt_status = 'auto_queued' if flag.status == 'reviewed_processed' else flag.hunt_status
        # A Jev pick held for the owner's approval (since 2026-09-29), or
        # approved and waiting for the nightly hunt to queue it, is a report
        # identified, as far as a reader is concerned; left out, the flag
        # would vanish from this public list while it waits.
        if hunt_status in ('awaiting_approval', 'approved'):
            hunt_status = 'found'
        out.append({
            'flag_id': flag.id,
            'company_id': c.id,
            'company_name': c.name,
            'ticker': c.ticker_symbol,
            'slug': c.slug,
            'release_title': nr.title,
            'release_date': nr.release_date.isoformat(),
            'release_url': nr.url,
            'report_type': flag.report_type,
            'project_name': flag.project_name,
            'expected_by': flag.expected_filing_by.isoformat(),
            'days_left': (flag.expected_filing_by - week_ending).days,
            'hunt_status': hunt_status,
        })
    return out


# ---------------------------------------------------------------------------
# release mix (replaces token themes as the structured signal)
# ---------------------------------------------------------------------------

def get_release_mix(week_ending: date) -> dict[str, Any]:
    start, end = get_week_window(week_ending)
    this_week = NewsRelease.objects.filter(release_date__gt=start, release_date__lte=end)
    prior4 = NewsRelease.objects.filter(
        release_date__gt=start - timedelta(days=28), release_date__lte=start,
    )
    counts = lambda qs: dict(  # noqa: E731
        qs.values_list('release_type').annotate(n=Count('id')).values_list('release_type', 'n')
    )
    return {
        'this_week': counts(this_week),
        'prior4_weekly_avg': {k: round(v / 4, 1) for k, v in counts(prior4).items()},
        'total': this_week.count(),
        'material': this_week.filter(is_material=True).count(),
        'total_prior4_avg': round(prior4.count() / 4, 1),
        'material_prior4_avg': round(prior4.filter(is_material=True).count() / 4, 1),
    }


# ---------------------------------------------------------------------------
# previous week, for the deltas on the headline numbers
# ---------------------------------------------------------------------------

def get_previous_week(week_ending: date) -> dict[str, Any]:
    """Headline numbers from the prior week's frozen snapshot when it has
    them, otherwise recomputed. Breadth is recomputed if the prior snapshot
    predates the breadth section."""
    from core.models import WeeklyIndustryReport  # local import avoids circular
    prev_end = week_ending - timedelta(days=WEEK_DAYS)
    prev = (
        WeeklyIndustryReport.objects
        .filter(week_ending=prev_end, status='completed')
        .only('data_snapshot')
        .first()
    )
    snap = (prev.data_snapshot if prev else None) or {}
    breadth = (snap.get('breadth') or {})
    if not breadth.get('summary'):
        breadth = get_breadth(prev_end)
    fin = snap.get('financings') or {}
    if not fin:
        fin = get_financings_in_window(prev_end)
    return {
        'week_ending': prev_end.isoformat(),
        'breadth': breadth.get('summary'),
        'cohort_medians': {c['commodity']: c['median'] for c in breadth.get('cohorts', [])},
        'financings': {'count': fin.get('count', 0), 'total_amount_usd': fin.get('total_amount_usd', 0)},
        'material_count': len(snap.get('material_releases') or []) if snap else None,
        'movers_count': len(snap.get('stock_movers') or []) if snap else None,
    }


# ---------------------------------------------------------------------------
# top-level collector
# ---------------------------------------------------------------------------

def get_index_week(week_ending: date) -> list[dict[str, Any]]:
    """The JMI indexes over the week: level, week change, best and worst
    member, names added or removed, and a 22-day series for the sparkline.
    `is_new` marks an index that went live within the last month of the
    week, so the page and the email introduce it. Empty until the indexes
    have values (core/index_calc.py)."""
    from core.index_briefing import base_label, is_new
    from core.index_calc import basket_on, basket_weighting, closes_as_of, last_trading_days
    from core.models import IndexDefinition, IndexEvent, IndexValue

    start, end = get_week_window(week_ending)
    out: list[dict[str, Any]] = []
    for idx in IndexDefinition.objects.filter(is_published=True).order_by('id'):
        v_end = IndexValue.objects.filter(index=idx, date__lte=end).order_by('-date').first()
        if v_end is None or v_end.date < start:
            continue   # not calculated this week (too few members since its last review)
        v_start = IndexValue.objects.filter(index=idx, date__lte=start).order_by('-date').first()
        rows = list(basket_on(idx, v_end.date))
        ids = [r.company_id for r in rows]
        c_end = closes_as_of(ids, v_end.date)
        c_start = closes_as_of(ids, start)
        rets = []
        for r in rows:
            a = c_start.get(r.company_id)
            b = c_end.get(r.company_id)
            if a and b and a[0] > 0:
                rets.append((float(Decimal(b[0]) / Decimal(a[0]) - 1) * 100.0, r))

        def member(item):
            ret, r = item
            return {'company_id': r.company_id, 'name': r.company.name, 'ticker': r.company.ticker_symbol,
                    'slug': r.company.slug or '', 'ret_pct': round(ret, 2)}

        events = IndexEvent.objects.filter(index=idx, date__gt=start, date__lte=end,
                                           kind__in=('reconstitution', 'deletion')).order_by('date')
        added, removed = [], []
        for e in events:
            d = e.detail or {}
            added += [a['name'] for a in d.get('adds', [])]
            removed += [x['name'] for x in d.get('drops', [])] + [x['name'] for x in d.get('removed', [])]
        days = last_trading_days(v_end.date, 22)
        series = [{'d': d.isoformat(), 'p': round(float(lv), 2)} for d, lv in
                  IndexValue.objects.filter(index=idx, date__in=days).order_by('date').values_list('date', 'level')]
        members = len(rows)
        # What moved it (2026-12-02): the two members that added and the two
        # that took away the most index points over the week
        # (index_calc.contributions). Never sinks the section.
        movers = None
        try:
            from core.index_calc import contributions
            moved = contributions(idx, start, v_end.date, top=2)
            if moved and (moved['up'] or moved['down']):
                movers = {'up': moved['up'], 'down': moved['down']}
        except Exception:  # noqa: BLE001
            logger.exception('Weekly report: index contributions failed for %s', idx.code)
        # Two decimals throughout: the narrative model quotes these figures
        # as given, and on 2026-10-30 the summary read "closed at
        # 645.228046, down -3.9886682864020777%".
        wow = _pct_change(v_start.level if v_start else None, v_end.level)
        since_base = _pct_change(idx.base_value, v_end.level)
        out.append({
            'code': idx.code, 'name': idx.name, 'date': v_end.date.isoformat(), 'level': round(float(v_end.level), 2),
            'wow_change_pct': round(wow, 2) if wow is not None else None,
            'since_base_pct': round(since_base, 2) if since_base is not None else None,
            'members': members,
            'small_sample': (not idx.is_master) and basket_weighting(rows) == 'equal',
            'status': v_end.status,
            'best': member(max(rets, key=lambda x: x[0])) if rets else None,
            'worst': member(min(rets, key=lambda x: x[0])) if rets else None,
            'added': added[:8], 'removed': removed[:8], 'series': series,
            'live_from': idx.live_from.isoformat() if idx.live_from else None,
            'base_label': base_label(idx),
            'is_new': is_new(idx, week_ending),
            'movers': movers,
        })
    return out


def collect_weekly_data(week_ending: date) -> dict[str, Any]:
    """
    One-shot collector used by the Celery task. Returns a single
    JSON-serializable dict suitable for `WeeklyIndustryReport.data_snapshot`.

    Keys present before 2026-09-22 keep their shape (the roundup pages, the
    social posts and the narrative read them); everything added since is a
    new key or a new field on an existing item.
    """
    start, end = get_week_window(week_ending)
    breadth = get_breadth(week_ending)
    returns = breadth['returns']
    metals = get_metal_changes(week_ending)
    metal_wow = {m['metal']: m['wow_change_pct'] for m in metals}
    for cohort in breadth['cohorts']:
        cohort['metal_wow'] = metal_wow.get(cohort['metal']) if cohort['metal'] else None

    slugs = dict(Company.objects.filter(is_deleted=False).values_list('id', 'slug'))
    commodity_by_company = _flagship_commodity_map(set(slugs))

    material = get_material_releases(week_ending)
    for r in material:
        hit = returns.get(str(r['company_id'])) or {}
        r['slug'] = slugs.get(r['company_id'], '')
        r['commodity'] = commodity_by_company.get(r['company_id'], 'other')
        r['ret'] = hit.get('ret')
        r['vol_multiple'] = hit.get('vol_multiple')

    movers = get_stock_movers(week_ending)
    mover_releases = get_mover_releases(week_ending, [m['company_id'] for m in movers])
    for m in movers:
        m['slug'] = slugs.get(m['company_id'], '')
        m['vol_multiple'] = (returns.get(str(m['company_id'])) or {}).get('vol_multiple')
        m['releases_in_window'] = mover_releases.get(m['company_id'], [])

    moved = {m['company_id'] for m in movers}
    had_news = {r['company_id'] for r in material}
    attention = []
    for g in get_ga4_top_companies(week_ending):
        hit = returns.get(str(g.get('company_id'))) or {}
        attention.append({
            **g,
            'slug': slugs.get(g.get('company_id'), ''),
            'moved': g.get('company_id') in moved,
            'had_news': g.get('company_id') in had_news,
            'ret': hit.get('ret'),
        })

    # The per-company map only existed to enrich the sections above.
    breadth = {k: v for k, v in breadth.items() if k != 'returns'}

    return {
        'week_ending': week_ending.isoformat(),
        'window_start': start.isoformat(),
        'window_end': end.isoformat(),
        'coverage': {
            'companies': Company.objects.filter(is_active=True, is_deleted=False).count(),
            'priced': breadth['summary']['n'],
        },
        'stock_movers': movers,
        'metals': metals,
        'gold_silver_ratio': get_gold_silver_ratio(metals),
        'indexes': get_index_week(week_ending),
        'financings': get_financings_in_window(week_ending),
        'technical_reports': get_new_technical_reports(week_ending),
        'material_releases': material,
        'emerging_themes': get_emerging_themes(week_ending),
        'ga4_top_companies': [
            {k: v for k, v in a.items() if k not in ('slug', 'moved', 'had_news', 'ret')}
            for a in attention
        ],
        'attention': attention,
        # What `attention` left out, for the methodology line: reports built
        # before 2026-11-03 lack the key, and their rows include Singapore.
        'attention_excluded_countries': list(EXCLUDED_COUNTRIES),
        # How the rows are ranked: 'engaged_sessions' since 2026-11-04;
        # absent on older reports, which ranked by page views.
        'attention_ranked_by': 'engaged_sessions',
        'breadth': breadth,
        'open_financings': get_open_financings(week_ending),
        'warrant_radar': get_warrant_radar(week_ending),
        'reports_due': get_reports_due(week_ending),
        'release_mix': get_release_mix(week_ending),
        'financial_filings': get_financial_filings(week_ending),
        'insider_activity': get_insider_activity(week_ending),
        'previous_week': get_previous_week(week_ending),
    }
