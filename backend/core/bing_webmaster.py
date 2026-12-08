"""Read-only client for the Bing Webmaster Tools API (2026-12-08).

Bing sends about as many clicks as Google, and its own numbers (searches,
pages, crawl errors, incoming links) were only on its website. This reads
them for `manage.py bing_webmaster`, in the frames the Search Console
scripts use. It never submits, blocks or changes anything: no method here
writes to Bing.

The API (learn.microsoft.com/en-us/bingwebmaster/api-protocols, read
2026-12-08): GET https://ssl.bing.com/webmaster/api.svc/json/<Method>
?siteUrl=...&apikey=..., answered as {"d": ...}, dates as
"/Date(1316156400000-0700)/". The same page says the legacy SOAP and POX
forms were retired on 2026-08-31; it does not say the JSON form went with
them, and no REST address was found to use instead. A refusal is reported
with its status and body, so a retired endpoint shows as such.

The key (Settings > API Access in Webmaster Tools) is BING_WEBMASTER_API_KEY
in the server .env. It covers every site of the account. It rides in the
query string, so no message here carries a request's URL: requests'
exceptions do, and are reduced to their class name.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

API = "https://ssl.bing.com/webmaster/api.svc/json/"
TIMEOUT = 45
LINK_PAGES_MAX = 20

_DATE = re.compile(r"/Date\((-?\d+)(?:[+-]\d{4})?\)/")


class BingApiError(RuntimeError):
    pass


def site_url() -> str:
    return getattr(settings, "BING_WEBMASTER_SITE_URL", "") or "https://juniorminingintelligence.com/"


def parse_date(value) -> date | None:
    """'/Date(1316156400000-0700)/' as the UTC day of its instant."""
    m = _DATE.search(value or "") if isinstance(value, str) else None
    if not m:
        return None
    return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).date()


def call(method: str, **params):
    """One GET; the answer's "d". Raises BingApiError, never with the URL."""
    key = getattr(settings, "BING_WEBMASTER_API_KEY", "")
    if not key:
        raise BingApiError("BING_WEBMASTER_API_KEY is not set in .env")
    query = {"siteUrl": site_url(), **params, "apikey": key}
    try:
        r = requests.get(API + method, params=query, timeout=TIMEOUT,
                         headers={"Accept": "application/json"})
    except requests.RequestException as exc:
        raise BingApiError(f"{method}: {type(exc).__name__}") from None
    if r.status_code != 200:
        raise BingApiError(f"{method}: HTTP {r.status_code}: {r.text[:300]}")
    try:
        body = r.json()
    except ValueError:
        raise BingApiError(f"{method}: not JSON: {r.text[:200]}") from None
    return body.get("d") if isinstance(body, dict) and "d" in body else body


def _since(days: int) -> date:
    return datetime.now(timezone.utc).date() - timedelta(days=days)


def traffic(days: int) -> list[dict]:
    """Daily clicks and impressions, oldest first (GetRankAndTrafficStats)."""
    cutoff = _since(days)
    rows = []
    for r in call("GetRankAndTrafficStats") or []:
        d = parse_date(r.get("Date"))
        if d and d >= cutoff:
            rows.append({"date": d, "clicks": r.get("Clicks") or 0, "impressions": r.get("Impressions") or 0})
    return sorted(rows, key=lambda r: r["date"])


def _ranked(method: str, days: int) -> list[dict]:
    """GetQueryStats / GetPageStats rows (weekly) summed per query or page
    over the window, the position weighted by impressions."""
    cutoff = _since(days)
    acc = defaultdict(lambda: {"clicks": 0, "impressions": 0, "imp_pos": 0.0, "pos_weight": 0})
    for r in call(method) or []:
        d = parse_date(r.get("Date"))
        if not d or d < cutoff:
            continue
        a = acc[r.get("Query") or ""]
        clicks, imps = r.get("Clicks") or 0, r.get("Impressions") or 0
        a["clicks"] += clicks
        a["impressions"] += imps
        # A row with no position (Bing sends -1) adds no weight: a query
        # seen only so would read position 0, the top of the page.
        if (r.get("AvgImpressionPosition") or 0) > 0 and imps:
            a["imp_pos"] += r["AvgImpressionPosition"] * imps
            a["pos_weight"] += imps
    out = []
    for key, a in acc.items():
        out.append({
            "key": key,
            "clicks": a["clicks"],
            "impressions": a["impressions"],
            "ctr": a["clicks"] / a["impressions"] if a["impressions"] else 0.0,
            "position": a["imp_pos"] / a["pos_weight"] if a["pos_weight"] else None,
        })
    return sorted(out, key=lambda r: (-r["clicks"], -r["impressions"]))


def queries(days: int) -> list[dict]:
    return _ranked("GetQueryStats", days)


def pages(days: int) -> list[dict]:
    return _ranked("GetPageStats", days)


def crawl(days: int) -> list[dict]:
    """Daily crawl counts, oldest first (GetCrawlStats, six months kept)."""
    cutoff = _since(days)
    rows = []
    for r in call("GetCrawlStats") or []:
        d = parse_date(r.get("Date"))
        if d and d >= cutoff:
            rows.append({"date": d, **{k: r.get(k) for k in (
                "CrawledPages", "InIndex", "InLinks", "CrawlErrors", "Code2xx", "Code301", "Code302",
                "Code4xx", "Code5xx", "BlockedByRobotsTxt", "ConnectionTimeout", "DnsFailures",
                "ContainsMalware", "AllOtherCodes")}})
    return sorted(rows, key=lambda r: r["date"])


def crawl_issues() -> list[dict]:
    """Addresses Bing reports a crawl issue for (GetCrawlIssues). `Issues` is
    a number in the JSON sample and a name in the XML one: kept as given."""
    return [{"url": r.get("Url"), "http_code": r.get("HttpCode"), "issues": r.get("Issues"),
             "in_links": r.get("InLinks")} for r in (call("GetCrawlIssues") or [])]


def link_counts(max_pages: int = LINK_PAGES_MAX) -> list[dict]:
    """Pages of the site with incoming links and how many (GetLinkCounts,
    pages numbered from 0)."""
    out, page = [], 0
    while page < max_pages:
        d = call("GetLinkCounts", page=page) or {}
        out += [{"url": l.get("Url"), "count": l.get("Count") or 0} for l in d.get("Links") or []]
        page += 1
        if page >= (d.get("TotalPages") or 0):
            break
    return sorted(out, key=lambda r: -r["count"])


def feeds() -> list[dict]:
    """The sitemaps Bing holds for the site (GetFeeds)."""
    return [{"url": r.get("Url"), "type": r.get("Type"), "status": r.get("Status"),
             "urls": r.get("UrlCount"), "submitted": parse_date(r.get("Submitted")),
             "last_crawled": parse_date(r.get("LastCrawled"))} for r in (call("GetFeeds") or [])]
