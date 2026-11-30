"""A news list a Q4 site draws from its own press-release feed (2026-11-30, Discovery Mining).

Discovery's /English/news-media/press-releases/default.aspx sends no release
in its markup: Q4's script draws the list from the site's own feed once the
page has loaded. The crawler's reader of the rendered list (strategy 4d.12)
took each item's PDF on q4cdn as its address and its headline wrapped as
'(Headline)"(opens in new window)', and missed the newest; none matched a
release on file. Discovery's old domain now redirects there, so nothing
after 2026-11-10 was stored. The feed is a plain request on the site's own
host:

    GET {origin}/feed/PressRelease.svc/GetPressReleaseList?LanguageId=1&bodyType=0
            &pressReleaseDateFilter=3&categoryId=00000000-0000-0000-0000-000000000000
            &pageSize=50&pageNumber=N&tagList=&includeTags=true&year=-1&excludeSelection=1
        -> {"GetPressReleaseListResult": [{"PressReleaseDate": "11/10/2026 06:00:00",
            "Headline": "...", "LinkToDetailPage": "/English/news-media/press-releases/
            press-releases-details/2026/<seo>/default.aspx", "DocumentPath": "https://s21.q4cdn.com/...pdf"}]}

The all-zero category is every category: Discovery's blog posts come too
(/English/dsv-tv-blog/...; the `Category` field is empty on both), and are
left out by their page's path. Each release is stored at its own page; its
PDF is named as not a release, so the rendered list's link to it is not
stored beside it.

No Django, no network: a page in, the requests' addresses and the items out.
"""
import html as html_lib
import re
from datetime import date
from typing import Dict, List, Optional
from urllib.parse import urlencode, urljoin, urlparse

PAGE_SIZE = 50
MAX_PAGES = 10
ALL_CATEGORIES = "00000000-0000-0000-0000-000000000000"
_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})\b")
_NOT_RELEASES = re.compile(r"blog", re.IGNORECASE)


def is_q4_page(html) -> bool:
    """A page Q4 built: its files come from q4cdn.com."""
    if isinstance(html, bytes):
        html = html.decode("utf-8", "replace")
    return bool(html) and "q4cdn.com" in html


def origin(page_url: str) -> str:
    parts = urlparse(page_url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


def feed_url(page_url: str, page: int = 0, size: int = PAGE_SIZE) -> Optional[str]:
    base = origin(page_url)
    if not base:
        return None
    query = [("LanguageId", 1), ("bodyType", 0), ("pressReleaseDateFilter", 3), ("categoryId", ALL_CATEGORIES),
             ("pageSize", size), ("pageNumber", page), ("tagList", ""), ("includeTags", "true"), ("year", -1),
             ("excludeSelection", 1)]
    return f"{base}/feed/PressRelease.svc/GetPressReleaseList?{urlencode(query)}"


def _day(value) -> str:
    match = _DATE_RE.match(str(value or "").strip())
    if not match:
        return ""
    month, day, year = (int(g) for g in match.groups())
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def items(payload, page_url: str) -> List[Dict]:
    """[{'title', 'href', 'date', 'pdf'}] from one answer, in its order
    (newest first): each release at its own page on the site, with the PDF
    the rendered list links instead. Blog posts and rows without a date,
    a headline or a page are left out."""
    rows = (payload or {}).get("GetPressReleaseListResult") if isinstance(payload, dict) else None
    base = origin(page_url)
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        title = " ".join(html_lib.unescape(str(row.get("Headline") or "")).split())
        day = _day(row.get("PressReleaseDate"))
        detail = str(row.get("LinkToDetailPage") or "").strip()
        if not title or not day or not detail or _NOT_RELEASES.search(urlparse(detail).path):
            continue
        out.append({"title": title, "href": urljoin(base + "/", detail), "date": day,
                    "pdf": str(row.get("DocumentPath") or "").strip()})
    return out


def page_count(payload) -> int:
    """How many rows the answer holds (a page shorter than PAGE_SIZE is the last)."""
    rows = (payload or {}).get("GetPressReleaseListResult") if isinstance(payload, dict) else None
    return len(rows or [])
