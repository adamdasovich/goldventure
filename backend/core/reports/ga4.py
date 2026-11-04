"""
Thin wrapper around the GA4 Data API for the weekly industry report.

Activates only when GA4_PROPERTY_ID and GA4_CREDENTIALS_PATH env vars are
set. Returns the most-engaged company profiles over the given window, joined to
Company by the numeric id parsed from /companies/{id}-{slug}. Views from
EXCLUDED_COUNTRIES are left out (crawler farms, see below), so a page's
figure here is lower than the GA4 UI's for the same window.

Install: `pip install google-analytics-data` (added to requirements.txt).
Server setup: drop the service-account JSON at GA4_CREDENTIALS_PATH and
grant the service-account "Viewer" on the GA4 property.
"""

from __future__ import annotations

import logging
import os
import re
from datetime import date
from typing import Any


logger = logging.getLogger(__name__)


COMPANY_PATH_RE = re.compile(r'^/companies/(\d+)(?:-([\w\-]+))?/?$')

# The same shape in RE2 for GA4's FULL_REGEXP match, so only profile paths
# come back. Filtering on the '/companies/' prefix alone returned 447 paths in
# the week to 2026-11-03 (news, financing and project subpages included)
# against a 200-row limit, and the profiles past the cut were never counted.
COMPANY_PATH_GA4_REGEX = r'/companies/\d+(-[\w-]+)?/?'

# Views from these countries are left out of the ranking. Singapore is where
# the cloud crawler farms geolocate: Alibaba Cloud's (its /24s blocked
# 2026-08-14; it kept rotating through the neighbouring ranges into November)
# and Tencent Cloud's from 2026-09-14, whose one-page, 2.6 s, zero-engagement
# sessions were 590 of 708 company-page views in the week to 2026-11-03.
# nginx blocks both now; this keeps the attention rows clean if a farm
# rotates past the blocks first. An empty tuple turns the exclusion off.
EXCLUDED_COUNTRIES = ('Singapore',)

# Ranked on engaged sessions (GA4: over 10 s, a key event, or two or more
# page views), not views, since 2026-11-04. What every crawler farm shared
# was behaviour, one page in ~2.6 s with zero engagement, while their
# addresses and countries kept rotating; a profile with no engaged session
# is left out. Views are still returned and shown. Keep the country
# exclusion until a few weeks of this ranking show it no longer matters.
RANK_METRIC = 'engagedSessions'

# A failed request used to look exactly like a week in which nobody opened a
# profile: both return [], so the Friday report published without its
# Attention section and the only trace was one logger.error line. A failure
# now mails the Socrates report recipients (the superusers, as
# claude_integration/billing.py does for credit), at most once per ALERT_TTL.
ALERT_KEY = 'ga4:failure-alert-sent'
ALERT_TTL = 24 * 3600


def _alert_failure(reason: str) -> None:
    """Mail the report recipients that the GA4 request failed. Never raises:
    the report still renders without the rows."""
    try:
        import time

        from django.core.cache import cache
        if cache.get(ALERT_KEY) is not None:
            return
        from core.notifications import _deliver
        from core.socrates_quality import report_recipients
        recipients = report_recipients()
        if not recipients:
            logger.error('GA4 failure alert: nobody to mail (SOCRATES_REPORT_EMAILS unset, no superuser address)')
            return
        subject = 'Weekly report: the GA4 request failed'
        text = (
            "The GA4 Data API request for the weekly industry report's company "
            f"attention rows failed:\n\n{reason}\n\n"
            "A report built now has no Attention section. Check the service "
            "account's access and GA4_PROPERTY_ID / GA4_CREDENTIALS_PATH, then "
            "`manage.py test_ga4` on the server; `refresh_weekly_report_sections` "
            "(run with the GA4 env file) fills the rows into a published report.\n\n"
            f"This alert is sent at most once every {ALERT_TTL // 3600} hours."
        )
        html = '<pre style="font: 13px/1.4 monospace">' + text.replace('&', '&amp;').replace('<', '&lt;') + '</pre>'
        delivered = 0
        for email in recipients:
            try:
                _deliver(subject, text, html, email)
                delivered += 1
            except Exception:  # noqa: BLE001
                logger.exception('GA4 failure alert: could not mail %s', email)
        if delivered:
            cache.set(ALERT_KEY, time.time(), ALERT_TTL)
    except Exception:  # noqa: BLE001
        logger.exception('GA4 failure alert could not be sent')


def _enabled() -> bool:
    return bool(
        os.environ.get('GA4_PROPERTY_ID')
        and os.environ.get('GA4_CREDENTIALS_PATH')
    )


def fetch_top_company_pageviews(
    start: date,
    end: date,
    top_n: int = 20,
) -> list[dict[str, Any]]:
    """
    Query GA4 for page views and engaged sessions grouped by pagePath for
    company profiles (/companies/{id}-{slug}), less EXCLUDED_COUNTRIES, and
    return the top N by engaged sessions (then views) joined to Company,
    each with `pageviews` and `engaged_sessions`. Profiles with no engaged
    session, and deleted or deactivated companies (their profiles 404), are
    dropped.

    Returns [] when GA4 is not configured or any error occurs — the report
    must always render even if engagement data is missing. An error (GA4
    configured but the request or the library failed) also mails the report
    recipients, so it is not mistaken for a week with no views.
    """
    if not _enabled():
        return []

    try:
        from google.analytics.data_v1beta import BetaAnalyticsDataClient
        from google.analytics.data_v1beta.types import (
            DateRange,
            Dimension,
            Metric,
            OrderBy,
            RunReportRequest,
            FilterExpression,
            FilterExpressionList,
            Filter,
        )
        from google.oauth2 import service_account
    except ImportError:
        logger.warning("google-analytics-data not installed — skipping GA4")
        _alert_failure('google-analytics-data is not installed in this venv, '
                       'although GA4_PROPERTY_ID and GA4_CREDENTIALS_PATH are set')
        return []

    try:
        creds = service_account.Credentials.from_service_account_file(
            os.environ['GA4_CREDENTIALS_PATH']
        )
        client = BetaAnalyticsDataClient(credentials=creds)

        dimension_filter = FilterExpression(filter=Filter(
            field_name='pagePath',
            string_filter=Filter.StringFilter(
                match_type=Filter.StringFilter.MatchType.FULL_REGEXP,
                value=COMPANY_PATH_GA4_REGEX,
            ),
        ))
        # GA4 refuses an InListFilter with no values, so an empty
        # EXCLUDED_COUNTRIES sends the path filter alone.
        if EXCLUDED_COUNTRIES:
            dimension_filter = FilterExpression(
                and_group=FilterExpressionList(expressions=[
                    dimension_filter,
                    FilterExpression(not_expression=FilterExpression(
                        filter=Filter(
                            field_name='country',
                            in_list_filter=Filter.InListFilter(
                                values=list(EXCLUDED_COUNTRIES),
                            ),
                        ),
                    )),
                ]),
            )

        request = RunReportRequest(
            property=f"properties/{os.environ['GA4_PROPERTY_ID']}",
            dimensions=[Dimension(name='pagePath')],
            metrics=[Metric(name='screenPageViews'), Metric(name=RANK_METRIC)],
            date_ranges=[DateRange(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
            )],
            dimension_filter=dimension_filter,
            # Most engaged first, so a limit that is ever reached drops the
            # least-engaged paths rather than whichever GA4 happens to list last.
            order_bys=[OrderBy(
                metric=OrderBy.MetricOrderBy(metric_name=RANK_METRIC),
                desc=True,
            )],
            limit=10000,
        )
        response = client.run_report(request)

    except Exception as e:
        logger.error("GA4 request failed: %s", e)
        _alert_failure(f'{type(e).__name__}: {e}')
        return []

    # Parse /companies/{id}-{slug} rows and aggregate by company_id:
    # [views, engaged sessions].
    rows_by_company_id: dict[int, list[int]] = {}
    for row in response.rows:
        path = row.dimension_values[0].value or ''
        views = int(row.metric_values[0].value or 0)
        engaged = int(row.metric_values[1].value or 0)
        m = COMPANY_PATH_RE.match(path)
        if not m:
            continue
        cid = int(m.group(1))
        totals = rows_by_company_id.setdefault(cid, [0, 0])
        totals[0] += views
        totals[1] += engaged

    # A profile nobody engaged with was seen only by bounces and crawlers.
    rows_by_company_id = {cid: t for cid, t in rows_by_company_id.items() if t[1] > 0}
    if not rows_by_company_id:
        return []

    from core.models import Company
    companies = {
        c.id: c for c in Company.objects.filter(
            id__in=rows_by_company_id.keys(), is_active=True, is_deleted=False,
        )
    }

    out = []
    for cid, (views, engaged) in rows_by_company_id.items():
        company = companies.get(cid)
        if not company:
            continue
        out.append({
            'company_id': cid,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'pageviews': views,
            'engaged_sessions': engaged,
        })

    out.sort(key=lambda r: (r['engaged_sessions'], r['pageviews']), reverse=True)
    return out[:top_n]
