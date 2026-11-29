"""A news page whose list QuoteMedia's widget draws (QMod "FullNews" or "FullNewsSummary").

Hercules Metals' /news/ and First Canadian Graphite's /investor-info/news/
(2026-11-29) send no release in their markup: QuoteMedia's loader script
reads the widget's settings from the page and draws the list from
app.quotemedia.com once the page has loaded. The crawler read nothing there;
Hercules had nothing on file after August 2024 (140 releases in QuoteMedia,
the newest of them its C$50M bought deal and Barrick's top-up of November
2026) and First Canadian Graphite nothing after February 2026.

The list is two plain requests away:

    POST https://app.quotemedia.com/auth/g/authenticate/dataTool/v0/<wmid>/<sha256 of the tool's name>
        -> {"token": "..."}
    GET  https://app.quotemedia.com/datatool/getHeadlines.json?topic=<symbol>&newslang=<lang>
             &page=N&resultsPerPage=50&src=...&webmasterId=<wmid>&token=<token>
        -> {"results": {"pagecount": 7, "news": [{"newsitem": [{"newsid", "datetime", "headline", ...}]}]}}

The webmaster id is the loader script's data-qmod-wmid; the tool, the
symbol, the language, the newswires and the address of each story's page
on the company's own site (storyURL + newsid) are the widget's
data-qmod-params. The tool's name in the token's address is the widget's
own, "FullNews" for data-qmod-tool="fullnews": SHA-256 of it reproduces the
address the widget uses. Only the page's own language is asked for, so a
bilingual feed does not give each release twice. A widget that names no
storyURL gives no address of the company's own and is not read.

No Django, no network: a page in, the requests' addresses and the items out.
"""
import hashlib
import html as html_lib
import json
import re
from typing import Dict, List, Optional
from urllib.parse import urlencode, urljoin, urlparse, urlunparse

APP = "https://app.quotemedia.com/"
PAGE_SIZE = 50
MAX_PAGES = 10
TOOLS = {"fullnews": "FullNews", "fullnewssummary": "FullNewsSummary"}

_LOADER_RE = re.compile(r"<script\b[^>]*\bid\s*=\s*[\"']qmod[\"'][^>]*>", re.IGNORECASE | re.DOTALL)
_WMID_RE = re.compile(r"data-qmod-wmid\s*=\s*[\"'](\d{3,9})[\"']", re.IGNORECASE)
_WIDGET_RE = re.compile(r"<div\b[^>]*\bdata-qmod-tool\s*=\s*[\"'](fullnews|fullnewssummary)[\"'][^>]*>",
                        re.IGNORECASE | re.DOTALL)
_PARAMS_RE = re.compile(r"data-qmod-params\s*=\s*(?:'([^']*)'|\"([^\"]*)\")", re.DOTALL)
_DAY_RE = re.compile(r"^(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")
# The regulator's own notices, which a feed tagged with the symbol carries
# ("IIROC Trading Halt - BIG", "Canadian Investment Regulatory Organization
# Trading Halt - BIG": five in Hercules' feed, 2026-11-29). Not the company's.
HALT_RE = re.compile(r"^(?:IIROC|CIRO|Canadian Investment Regulatory Organization)\b.*\btrad(?:e|ing)\s+"
                     r"(?:halt|resum)", re.IGNORECASE)


def _csv(value) -> List[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def page_spec(html, page_url: str) -> Optional[Dict]:
    """The widget's settings: {'wmid', 'tool', 'symbol', 'lang', 'src', 'no_src', 'story_base'},
    or None when the page carries no QuoteMedia news widget or leaves one of them unsaid."""
    if isinstance(html, bytes):
        html = html.decode("utf-8", "replace")
    if not html or "data-qmod-tool" not in html:
        return None
    loader = _LOADER_RE.search(html)
    wmid = _WMID_RE.search(loader.group(0)) if loader else None
    widget = _WIDGET_RE.search(html)
    if not wmid or not widget:
        return None
    raw = _PARAMS_RE.search(widget.group(0))
    if not raw:
        return None
    try:
        params = json.loads(html_lib.unescape(raw.group(1) or raw.group(2) or ""))
    except (ValueError, TypeError):
        return None
    symbol = str(params.get("symbol") or "").strip()
    story = str(params.get("storyURL") or "").strip()
    if not symbol or not story:
        return None
    lang = str(params.get("lang") or "en").strip().split(",")[0] or "en"
    return {
        "wmid": wmid.group(1),
        "tool": TOOLS[widget.group(1).lower()],
        "symbol": symbol,
        "lang": lang,
        "src": _csv(params.get("src")),
        "no_src": _csv(params.get("noSrc")),
        "story_base": urljoin(_as_directory(page_url), story),
    }


def _as_directory(page_url: str) -> str:
    """The page's address as the base a browser resolves its relative links
    against. A news page named without its trailing slash ("/investor-info/news")
    is served at "/investor-info/news/": joined to the bare form, FCG's
    "details-news?qmodStoryID=" became /investor-info/details-news?..., which
    redirects to the listing and drops the story (31 rows, 2026-11-29)."""
    parts = urlparse(page_url or "")
    last = parts.path.rsplit("/", 1)[-1]
    if parts.path and not parts.path.endswith("/") and "." not in last:
        return urlunparse(parts._replace(path=parts.path + "/"))
    return page_url


def auth_url(spec: Dict) -> str:
    return f"{APP}auth/g/authenticate/dataTool/v0/{spec['wmid']}/{hashlib.sha256(spec['tool'].encode()).hexdigest()}"


def headlines_url(spec: Dict, token: str, page: int) -> str:
    query = [("topic", spec["symbol"]), ("newslang", spec["lang"]), ("page", page), ("resultsPerPage", PAGE_SIZE),
             ("summary", "false"), ("videoonly", "false"), ("skipCount", "false")]
    query += [("src", s) for s in spec["src"]] + [("noSrc", s) for s in spec["no_src"]]
    query += [("webmasterId", spec["wmid"]), ("qmodTool", spec["tool"]), ("token", token)]
    return f"{APP}datatool/getHeadlines.json?{urlencode(query)}"


def token(payload) -> str:
    return str((payload or {}).get("token") or "") if isinstance(payload, dict) else ""


def items(payload, spec: Dict) -> List[Dict]:
    """[{'title', 'href', 'date', 'newsid'}] from one answer, in its order (newest first)."""
    results = (payload or {}).get("results") if isinstance(payload, dict) else None
    out = []
    for group in (results or {}).get("news") or []:
        for item in (group or {}).get("newsitem") or []:
            newsid = item.get("newsid")
            title = html_lib.unescape(str(item.get("headline") or "")).strip()
            day = _DAY_RE.match(str(item.get("datetime") or ""))
            if not newsid or not title or not day or HALT_RE.search(title):
                continue
            out.append({"title": title, "href": f"{spec['story_base']}{newsid}", "date": day.group(0),
                        "newsid": str(newsid)})
    return out


# ---------------------------------------------------------------------------
# A story page: one release, drawn by the widget "fullnewsstory" (2026-11-29).
# The page sends the loader and an empty widget; the release's id is the
# page address's qmodStoryID. Read plainly, the page is the site's menus, which
# is what the 94 Hercules and FCG rows of that day stored as their text. The
# story is getStory.json, with a token for the tool "FullNewsStory".
# ---------------------------------------------------------------------------
STORY_TOOL = "FullNewsStory"
_STORY_WIDGET_RE = re.compile(r"<div\b[^>]*\bdata-qmod-tool\s*=\s*[\"']fullnewsstory[\"']", re.IGNORECASE)
_STORY_ID_RE = re.compile(r"[?&](?:qmodStoryID|storyId)=(\d{6,25})\b", re.IGNORECASE)


def story_spec(html, page_url: str) -> Optional[Dict]:
    """{'wmid', 'story_id'} for a QuoteMedia story page, else None."""
    if isinstance(html, bytes):
        html = html.decode("utf-8", "replace")
    if not html or not _STORY_WIDGET_RE.search(html):
        return None
    loader = _LOADER_RE.search(html)
    wmid = _WMID_RE.search(loader.group(0)) if loader else None
    story = _STORY_ID_RE.search(page_url or "")
    if not wmid or not story:
        return None
    return {"wmid": wmid.group(1), "story_id": story.group(1)}


def story_auth_url(spec: Dict) -> str:
    return f"{APP}auth/g/authenticate/dataTool/v0/{spec['wmid']}/{hashlib.sha256(STORY_TOOL.encode()).hexdigest()}"


def story_url(spec: Dict, token: str) -> str:
    query = [("storyId", spec["story_id"]), ("webmasterId", spec["wmid"]), ("qmodTool", STORY_TOOL), ("token", token)]
    return f"{APP}datatool/getStory.json?{urlencode(query)}"


def story_html(payload) -> str:
    """The release's own HTML from a getStory.json answer ('' when there is none)."""
    try:
        return str(payload["qmcistory"]["qmnews"]["qmstory"].get("qmtext") or "")
    except (KeyError, TypeError, AttributeError):
        return ""


def total_pages(payload) -> int:
    results = (payload or {}).get("results") if isinstance(payload, dict) else None
    try:
        return int((results or {}).get("pagecount") or 0)
    except (TypeError, ValueError):
        return 0
