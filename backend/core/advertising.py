"""
The /advertise media kit: the rate card (the one place its prices are
written down) and the monthly audience snapshot it quotes.

Prices and gates are the "JMI Advertising Revenue Plan" doc's, accepted by
the owner on 2026-11-09: founding rates for the first buyers, list rates once
gate A is met. Only what can be bought today is priced on the page (the
Core Shack); the directory's paid tiers are named as coming.

The audience is GA4 for the last full calendar month (Toronto), with the
crawler countries excluded (Singapore, as core/reports/ga4.py does, and
China, whose sessions are bot-shaped: 0.15 s from scattered ISP addresses)
and the proxy crawler's screen (EXCLUDED_SCREENS: Windows at 1280x1200, the
test components/GoogleAnalytics.tsx tags; 743 of 3,057 sessions in the 28
days to 2026-11-26, from 30 countries; the GA4 data filter of 2026-11-26
drops it at collection from then on but is not retroactive), plus the
platform's own counts from the database. GA4 credentials live in
/etc/goldventure/ga4.env, which the Celery worker and beat load; the
management command reads that file itself when the variables are missing.
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

CURRENCY = 'CAD'
# The Core Shack terms: (term, what it buys, founding, list). The prices are
# the defaults; the owner's prices live in AdvertisingRates (/admin/advertise).
CORE_SHACK_RATES = [
    ('Week', 'One week, Monday to Sunday', 150, 500),
    ('Month', 'Four weeks within a quarter', 500, 1600),
    ('Quarter', 'Six weeks within a quarter', 700, 2250),
    ('Year', 'Twelve weeks within a year', 1300, 4200),
]
# A week that shows fewer teaser impressions than this is followed by a free one.
MAKE_GOOD_IMPRESSIONS = 150
# Gate A: list rates apply from here (engaged sessions a month, two months running).
LIST_RATE_ENGAGED_SESSIONS = 3000
# A founding directory listing, a year (the directory's paid tiers are not sold yet).
DIRECTORY_FOUNDING = 300
# Core Shack weeks included in each year of a paid annual company plan
# (accepted 2026-11-09). Scheduled by the admin on /admin/core-shack with
# paid_by='company_plan'; plan_weeks() is the count the form checks.
COMPANY_PLAN_CORE_SHACK_WEEKS = 2
EXCLUDED_COUNTRIES = ('Singapore', 'China')
# (screenResolution, operatingSystem) pairs left out of the audience.
EXCLUDED_SCREENS = (('1280x1200', 'Windows'),)
GA4_ENV_FILE = '/etc/goldventure/ga4.env'

PRICE_RANGE = (0, 100_000)
MAKE_GOOD_RANGE = (0, 100_000)
LIST_RATE_RANGE = (100, 10_000_000)
SETTINGS_FIELDS = ('make_good_impressions', 'list_rate_engaged_sessions', 'directory_founding')


def rate_card(row=None) -> Dict:
    """The card /advertise shows: ``row`` is the AdvertisingRates row, None
    for the defaults."""
    prices = (getattr(row, 'core_shack', None) or {}) if row is not None else {}
    card = []
    for term, buys, founding, list_price in CORE_SHACK_RATES:
        p = prices.get(term) or {}
        card.append({'term': term, 'buys': buys,
                     'founding': int(p.get('founding', founding)), 'list': int(p.get('list', list_price))})
    from .company_stripe_service import COMPANY_PRICING
    return {
        'currency': CURRENCY,
        'core_shack': card,
        'make_good_impressions': getattr(row, 'make_good_impressions', MAKE_GOOD_IMPRESSIONS),
        'list_rate_engaged_sessions': getattr(row, 'list_rate_engaged_sessions', LIST_RATE_ENGAGED_SESSIONS),
        'directory_founding': getattr(row, 'directory_founding', DIRECTORY_FOUNDING),
        'company_plan_weeks': COMPANY_PLAN_CORE_SHACK_WEEKS,
        'company_plan_annual': COMPANY_PRICING['year'] // 100,
    }


def feature_weeks(start: date, end: date) -> int:
    """Weeks a feature's window uses: seven days or part of them is one."""
    return max(1, -(-((end - start).days + 1) // 7))


def plan_weeks(company, exclude_feature_id: Optional[int] = None) -> Dict:
    """The annual company plan's Core Shack allowance for ``company`` in its
    current plan year: {'eligible', 'reason', 'period_start', 'period_end',
    'included', 'used', 'remaining'}. Only a paid annual plan ('active', not
    a trial) counts; its plan year is Stripe's current billing period."""
    from .models import CoreShackFeature
    from .models.properties import CompanySubscription

    out = {'eligible': False, 'reason': '', 'period_start': None, 'period_end': None,
           'included': COMPANY_PLAN_CORE_SHACK_WEEKS, 'used': 0, 'remaining': 0}
    sub = CompanySubscription.objects.filter(company=company).first()
    if sub is None:
        out['reason'] = 'No company plan.'
        return out
    if sub.plan_type != 'annual':
        out['reason'] = 'The company plan is monthly; the weeks come with the annual plan.'
        return out
    if sub.status != 'active':
        out['reason'] = f'The annual plan is {sub.get_status_display().lower()}, not paid and active.'
        return out
    if not (sub.current_period_start and sub.current_period_end):
        out['reason'] = 'The annual plan has no billing period on record.'
        return out
    lo, hi = sub.current_period_start.date(), sub.current_period_end.date()
    qs = CoreShackFeature.objects.filter(company=company, paid_by='company_plan',
                                         start_date__gte=lo, start_date__lt=hi)
    if exclude_feature_id:
        qs = qs.exclude(pk=exclude_feature_id)
    used = sum(feature_weeks(s, e) for s, e in qs.values_list('start_date', 'end_date'))
    out.update(eligible=True, period_start=lo.isoformat(), period_end=hi.isoformat(), used=used,
               remaining=max(0, COMPANY_PLAN_CORE_SHACK_WEEKS - used))
    return out


def check_plan_week(company, start: date, end: date, exclude_feature_id: Optional[int] = None) -> Optional[str]:
    """None when a feature from ``start`` to ``end`` fits the company's
    annual plan allowance, otherwise the reason it does not."""
    plan = plan_weeks(company, exclude_feature_id)
    if not plan['eligible']:
        return f"{company.name} cannot use plan weeks: {plan['reason']}"
    if not (plan['period_start'] <= start.isoformat() < plan['period_end']):
        return (f"The plan year runs {plan['period_start']} to {plan['period_end']}; "
                f"a plan week must start inside it.")
    weeks = feature_weeks(start, end)
    if weeks > plan['remaining']:
        return (f"This feature uses {weeks} week(s); the plan has {plan['remaining']} of "
                f"{plan['included']} left this plan year (to {plan['period_end']}).")
    return None


def _whole(value, lo: int, hi: int) -> Tuple[Optional[int], Optional[str]]:
    if isinstance(value, bool):
        return None, 'A whole number.'
    try:
        n = int(str(value).replace(',', '').strip())
    except (TypeError, ValueError):
        return None, 'A whole number.'
    if not lo <= n <= hi:
        return None, f'Between {lo:,} and {hi:,}.'
    return n, None


def validate_rates(body: Dict, current: Dict) -> Tuple[Dict, Dict]:
    """(changes, errors) for a PATCH to the rate card. ``current`` is
    rate_card(row). ``body`` may carry ``core_shack`` as
    [{term, founding, list}] and any of SETTINGS_FIELDS; anything else is
    ignored. Changes hold the full price dict (every term) when any price
    is sent. A founding price above the term's list price is refused."""
    errors: Dict[str, str] = {}
    changes: Dict = {}
    terms = [t for t, *_ in CORE_SHACK_RATES]
    if 'core_shack' in body:
        sent = body.get('core_shack')
        if not isinstance(sent, list):
            errors['core_shack'] = 'A list of terms.'
        else:
            prices = {r['term']: {'founding': r['founding'], 'list': r['list']} for r in current['core_shack']}
            for item in sent:
                term = (item or {}).get('term') if isinstance(item, dict) else None
                if term not in terms:
                    errors['core_shack'] = f"Unknown term {term!r}."
                    continue
                for key in ('founding', 'list'):
                    if key in item:
                        n, err = _whole(item[key], *PRICE_RANGE)
                        if err:
                            errors[f'{term}.{key}'] = err
                        else:
                            prices[term][key] = n
            for term in terms:
                if (f'{term}.founding' not in errors and f'{term}.list' not in errors
                        and prices[term]['founding'] > prices[term]['list']):
                    errors[f'{term}.founding'] = 'No more than the list price.'
            changes['core_shack'] = prices
    ranges = {'make_good_impressions': MAKE_GOOD_RANGE, 'list_rate_engaged_sessions': LIST_RATE_RANGE,
              'directory_founding': PRICE_RANGE}
    for field in SETTINGS_FIELDS:
        if field in body:
            n, err = _whole(body[field], *ranges[field])
            if err:
                errors[field] = err
            else:
                changes[field] = n
    return changes, errors


def last_full_month(today: Optional[date] = None) -> Tuple[date, date]:
    from .trading_calendar import today_et
    today = today or today_et()
    end = today.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


def _load_ga4_env() -> None:
    if os.environ.get('GA4_PROPERTY_ID') and os.environ.get('GA4_CREDENTIALS_PATH'):
        return
    try:
        with open(GA4_ENV_FILE) as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    k, v = line.split('=', 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


def audience_filter():
    """The GA4 dimension filter every audience request carries: none of the
    EXCLUDED_COUNTRIES and none of the EXCLUDED_SCREENS."""
    from google.analytics.data_v1beta.types import Filter, FilterExpression, FilterExpressionList

    def exact(field, value):
        return FilterExpression(filter=Filter(field_name=field, string_filter=Filter.StringFilter(
            value=value, match_type=Filter.StringFilter.MatchType.EXACT)))

    left_out = [FilterExpression(filter=Filter(
        field_name='country', in_list_filter=Filter.InListFilter(values=list(EXCLUDED_COUNTRIES))))]
    for resolution, os_name in EXCLUDED_SCREENS:
        left_out.append(FilterExpression(and_group=FilterExpressionList(expressions=[
            exact('screenResolution', resolution), exact('operatingSystem', os_name)])))
    return FilterExpression(and_group=FilterExpressionList(expressions=[
        FilterExpression(not_expression=e) for e in left_out]))


def ga4_figures(start: date, end: date) -> Dict:
    """{'totals', 'by_month', 'countries', 'core_shack_impressions'} for the
    period, crawler countries and screens excluded; {'error': ...} when GA4
    is not reachable. by_month covers the two months before the period too."""
    _load_ga4_env()
    if not (os.environ.get('GA4_PROPERTY_ID') and os.environ.get('GA4_CREDENTIALS_PATH')):
        return {'error': 'GA4 is not configured'}
    try:
        from google.analytics.data_v1beta import BetaAnalyticsDataClient
        from google.analytics.data_v1beta.types import (
            DateRange, Dimension, Filter, FilterExpression, FilterExpressionList, Metric, OrderBy,
            RunReportRequest,
        )
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_file(
            os.environ['GA4_CREDENTIALS_PATH'], scopes=['https://www.googleapis.com/auth/analytics.readonly'])
        client = BetaAnalyticsDataClient(credentials=creds)
        prop = f"properties/{os.environ['GA4_PROPERTY_ID']}"
        not_bots = audience_filter()
        mets = ['sessions', 'engagedSessions', 'screenPageViews', 'activeUsers']

        def run(dims, metrics, rng, extra=None, limit=50, order=None):
            flt = not_bots if extra is None else FilterExpression(
                and_group=FilterExpressionList(expressions=[not_bots, extra]))
            req = RunReportRequest(property=prop, dimensions=[Dimension(name=d) for d in dims],
                                   metrics=[Metric(name=m) for m in metrics],
                                   date_ranges=[DateRange(start_date=rng[0].isoformat(), end_date=rng[1].isoformat())],
                                   dimension_filter=flt, limit=limit, order_bys=order or [])
            return client.run_report(req).rows

        period = (start, end)
        rows = run([], mets, period)
        totals = dict(zip(mets, (int(float(v.value)) for v in rows[0].metric_values))) if rows else {}
        trend_start = (start.replace(day=1) - timedelta(days=1)).replace(day=1)
        trend_start = (trend_start - timedelta(days=1)).replace(day=1)
        by_month = [{'month': r.dimension_values[0].value,
                     **dict(zip(mets, (int(float(v.value)) for v in r.metric_values)))}
                    for r in run(['yearMonth'], mets, (trend_start, end),
                                 order=[OrderBy(dimension=OrderBy.DimensionOrderBy(dimension_name='yearMonth'))])]
        countries = [{'country': r.dimension_values[0].value, 'engaged_sessions': int(r.metric_values[0].value)}
                     for r in run(['country'], ['engagedSessions'], period, limit=8,
                                  order=[OrderBy(metric=OrderBy.MetricOrderBy(metric_name='engagedSessions'),
                                                 desc=True)])]
        shack = FilterExpression(filter=Filter(field_name='eventName', string_filter=Filter.StringFilter(
            value='core_shack_impression')))
        shack_rows = run([], ['eventCount'], period, extra=shack)
        return {
            'totals': totals, 'by_month': by_month, 'countries': countries,
            'core_shack_impressions': int(shack_rows[0].metric_values[0].value) if shack_rows else 0,
        }
    except Exception as e:  # noqa: BLE001 - reported on the snapshot, never raised
        logger.warning(f'[ADVERTISE] GA4 failed: {type(e).__name__}: {e}')
        return {'error': f'{type(e).__name__}: {e}'[:300]}


def platform_figures(start: date, end: date) -> Dict:
    from django.db.models import Count
    from django.utils import timezone

    from .models import Company, NewsRelease, SocratesSpend, SocratesTurn, User
    from .models.services import ServiceProvider
    from .models.users import WeeklyMailLog

    from datetime import datetime, time

    tz = timezone.get_current_timezone()
    lo = timezone.make_aware(datetime.combine(start, time.min), tz)
    hi = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz)
    users = User.objects.filter(is_active=True)
    labels = dict(User.USER_TYPES)
    last_send = (WeeklyMailLog.objects.filter(kind='industry_report', week_ending__lte=end)
                 .order_by('-week_ending').values_list('week_ending', flat=True).first())
    return {
        'accounts': users.filter(date_joined__lt=hi).count(),
        'accounts_joined': users.filter(date_joined__gte=lo, date_joined__lt=hi).count(),
        'account_types': [{'type': labels.get(r['user_type'], r['user_type']), 'n': r['n']}
                          for r in users.filter(date_joined__lt=hi).exclude(user_type='admin')
                          .values('user_type').annotate(n=Count('id')).order_by('-n')],
        'weekly_snapshot_recipients': (WeeklyMailLog.objects.filter(kind='industry_report', week_ending=last_send)
                                       .count() if last_send else 0),
        # Saved answer turns (stored since 2026-10-10) or the spend ledger
        # (every answer, saved or not, since 2026-11-07), whichever is more:
        # the ledger alone reads 0 for any month before it existed.
        'socrates_answers': max(
            SocratesTurn.objects.filter(role='assistant', created_at__gte=lo, created_at__lt=hi).count(),
            SocratesSpend.objects.filter(created_at__gte=lo, created_at__lt=hi).count()),
        'companies_covered': Company.objects.filter(is_active=True, is_deleted=False).count(),
        'releases_12m': NewsRelease.objects.filter(release_date__gt=end - timedelta(days=365),
                                                   release_date__lte=end).count(),
        'service_firms': ServiceProvider.objects.filter(is_active=True, is_deleted=False,
                                                        status__in=ServiceProvider.PUBLIC_STATUSES).count(),
    }


def build_snapshot(start: Optional[date] = None, end: Optional[date] = None) -> Dict:
    if start is None or end is None:
        start, end = last_full_month()
    return {'period_start': start.isoformat(), 'period_end': end.isoformat(),
            'ga4': ga4_figures(start, end), 'platform': platform_figures(start, end),
            'excluded_countries': list(EXCLUDED_COUNTRIES),
            'excluded_screens': [{'resolution': res, 'os': os_name} for res, os_name in EXCLUDED_SCREENS]}


def save_snapshot(data: Dict):
    """Write (or replace) the month's row. A GA4 failure keeps the previous
    month's GA4 block out of it: the page then falls back to the last row
    that has one."""
    from .models.advertising import AudienceSnapshot
    row, _ = AudienceSnapshot.objects.update_or_create(
        period_end=date.fromisoformat(data['period_end']),
        defaults={'period_start': date.fromisoformat(data['period_start']), 'data': data})
    return row


def latest_snapshot() -> Optional[Dict]:
    """The newest snapshot whose GA4 block is complete."""
    from .models.advertising import AudienceSnapshot
    for row in AudienceSnapshot.objects.order_by('-period_end')[:6]:
        if not (row.data.get('ga4') or {}).get('error'):
            return row.data
    return None


def month_label(iso: str) -> str:
    d = date.fromisoformat(iso)
    return d.strftime('%B %Y')


def summary_lines(data: Dict) -> List[str]:
    ga, pf = data.get('ga4') or {}, data.get('platform') or {}
    t = ga.get('totals') or {}
    lines = [f"{data['period_start']} to {data['period_end']}"]
    if ga.get('error'):
        lines.append(f"GA4: {ga['error']}")
    else:
        lines.append(f"GA4: {t.get('sessions', 0):,} sessions, {t.get('engagedSessions', 0):,} engaged, "
                     f"{t.get('screenPageViews', 0):,} page views, {t.get('activeUsers', 0):,} users; "
                     f"Core Shack impressions {ga.get('core_shack_impressions', 0):,}")
    lines.append(f"Platform: {pf.get('accounts', 0):,} accounts (+{pf.get('accounts_joined', 0)}), "
                 f"{pf.get('weekly_snapshot_recipients', 0):,} Snapshot recipients, "
                 f"{pf.get('socrates_answers', 0):,} Socrates answers, {pf.get('companies_covered', 0)} companies")
    return lines
