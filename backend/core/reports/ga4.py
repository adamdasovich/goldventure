"""
Thin wrapper around the GA4 Data API for the weekly industry report.

Activates only when GA4_PROPERTY_ID and GA4_CREDENTIALS_PATH env vars are
set. Returns top-viewed company profiles over the given window, joined to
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
    Query GA4 for screen_page_views grouped by pagePath for company profiles
    (/companies/{id}-{slug}), less views from EXCLUDED_COUNTRIES, and return
    the top N joined to Company. Deleted and deactivated companies are
    dropped: their profiles 404.

    Returns [] when GA4 is not configured or any error occurs — the report
    must always render even if engagement data is missing.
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
            metrics=[Metric(name='screenPageViews')],
            date_ranges=[DateRange(
                start_date=start.isoformat(),
                end_date=end.isoformat(),
            )],
            dimension_filter=dimension_filter,
            # Most viewed first, so a limit that is ever reached drops the
            # least-viewed paths rather than whichever GA4 happens to list last.
            order_bys=[OrderBy(
                metric=OrderBy.MetricOrderBy(metric_name='screenPageViews'),
                desc=True,
            )],
            limit=10000,
        )
        response = client.run_report(request)

    except Exception as e:
        logger.error("GA4 request failed: %s", e)
        return []

    # Parse /companies/{id}-{slug} rows and aggregate by company_id
    rows_by_company_id: dict[int, int] = {}
    for row in response.rows:
        path = row.dimension_values[0].value or ''
        views = int(row.metric_values[0].value or 0)
        m = COMPANY_PATH_RE.match(path)
        if not m:
            continue
        cid = int(m.group(1))
        rows_by_company_id[cid] = rows_by_company_id.get(cid, 0) + views

    if not rows_by_company_id:
        return []

    from core.models import Company
    companies = {
        c.id: c for c in Company.objects.filter(
            id__in=rows_by_company_id.keys(), is_active=True, is_deleted=False,
        )
    }

    out = []
    for cid, views in rows_by_company_id.items():
        company = companies.get(cid)
        if not company:
            continue
        out.append({
            'company_id': cid,
            'company_name': company.name,
            'ticker': company.ticker_symbol,
            'pageviews': views,
        })

    out.sort(key=lambda r: r['pageviews'], reverse=True)
    return out[:top_n]
