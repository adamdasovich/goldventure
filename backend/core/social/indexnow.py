"""IndexNow: tell Bing (and the engines that share its feed) a URL changed.

Bing's equivalent of Google's "Request indexing", but a protocol: POST a
list of URLs with a key that is also served as a text file at the site root,
and the engine crawls them within minutes rather than on its own schedule.
Bing showed three times Google's clicks in the first three months, so this
is worth the twenty lines.

The key is not a secret; its only job is to prove the submitter controls
the host, which the key file at https://{host}/{key}.txt establishes.
"""
import html
import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

ENDPOINT = "https://api.indexnow.org/indexnow"
HOST = "juniorminingintelligence.com"
MAX_PER_REQUEST = 10_000


class IndexNowError(RuntimeError):
    pass


def key_location() -> str:
    return f"https://{HOST}/{settings.INDEXNOW_KEY}.txt"


def submit_urls(urls) -> dict:
    """Submit up to 10,000 URLs. Returns {'status': int, 'count': int}.

    200 and 202 both mean accepted. 403 means the key file is not being
    served; 422 means a URL is not on this host; 429 means slow down.
    """
    key = settings.INDEXNOW_KEY
    if not key:
        raise IndexNowError("INDEXNOW_KEY is not set")
    urls = [u for u in dict.fromkeys(urls) if u.startswith(f"https://{HOST}/") or u == f"https://{HOST}"]
    if not urls:
        return {"status": 0, "count": 0}
    if len(urls) > MAX_PER_REQUEST:
        raise IndexNowError(f"{len(urls)} URLs exceeds the {MAX_PER_REQUEST} per-request limit")

    body = {"host": HOST, "key": key, "keyLocation": key_location(), "urlList": urls}
    r = requests.post(ENDPOINT, json=body, timeout=30,
                      headers={"Content-Type": "application/json; charset=utf-8"})
    if r.status_code not in (200, 202):
        logger.error("IndexNow rejected %d URLs: HTTP %s %s", len(urls), r.status_code, r.text[:300])
        raise IndexNowError(f"HTTP {r.status_code}: {r.text[:300]}")
    logger.info("IndexNow accepted %d URLs (HTTP %s)", len(urls), r.status_code)
    return {"status": r.status_code, "count": len(urls)}


def _live_sitemap() -> str:
    """The live sitemap's page entries as one document. /sitemap.xml is an
    index of one sitemap per template since 2026-12-11; core/sitemap_read
    joins its children. Raises requests.RequestException, or SitemapError
    when a child does not load."""
    from core.sitemap_read import SITEMAP_PATH, expand

    def get(path: str) -> str:
        r = requests.get(f"https://{HOST}{path}", timeout=60)
        r.raise_for_status()
        return r.text

    return expand(get(SITEMAP_PATH), get)


def sitemap_urls() -> list[str]:
    """Every <loc> in the live sitemap."""
    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", _live_sitemap())


# ---------------------------------------------------------------------------
# The sitemap sweep (2026-12-08): every address whose lastmod moved.
#
# Until then IndexNow heard of the weekly report's four pages and nothing
# else; Bing found every other change on its own crawl. The sitemap's lastmod
# is the site's own record of a change (a profile and its news archive carry
# the newest release's date, an insider page its last filing, a published
# piece its publish time, static pages lib/routeLastModified.ts), so the
# sweep sends what the sitemap says changed and keeps no list of its own:
# an address it has never sent, or whose lastmod differs from the one it
# last sent. An address with no lastmod is sent once, when first seen.
#
# The record of what was sent lives in the cache (Redis) with no expiry. Lost,
# the next run sends the whole sitemap once, which is what
# `indexnow_submit --sitemap` does by hand. Addresses that leave the sitemap
# stay in the record, so one that returns with the same lastmod (a render
# whose company fetch failed, then a good one) is not sent twice.
# ---------------------------------------------------------------------------

SENT_KEY = "indexnow:sitemap-sent:v1"

_URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.S)
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_LASTMOD = re.compile(r"<lastmod>\s*([^<\s]+)\s*</lastmod>")


def parse_sitemap(xml: str) -> dict[str, str]:
    """{address: lastmod} for each <url> of a sitemap, '' where it has none,
    in the sitemap's order."""
    entries: dict[str, str] = {}
    for block in _URL_BLOCK.findall(xml or ""):
        loc = _LOC.search(block)
        if not loc:
            continue
        mod = _LASTMOD.search(block)
        entries[html.unescape(loc.group(1))] = mod.group(1) if mod else ""
    return entries


def fetch_sitemap() -> dict[str, str]:
    return parse_sitemap(_live_sitemap())


def changed_urls(entries: dict[str, str], sent: dict[str, str]) -> list[str]:
    """The addresses never sent, or whose lastmod is not the one last sent."""
    return [u for u, mod in entries.items() if u not in sent or sent[u] != mod]


def submit_sitemap_changes(apply: bool = False, entries: dict | None = None) -> dict:
    """Send IndexNow the sitemap addresses that changed since the last send.

    A dry run (apply=False) sends and records nothing. With apply, each
    batch accepted is recorded at once, so a refusal later (a 429) leaves
    the rest for the next run. Raises IndexNowError on a refusal and
    requests.RequestException when the sitemap cannot be read.
    """
    from django.core.cache import cache

    if entries is None:
        entries = fetch_sitemap()
    sent = cache.get(SENT_KEY) or {}
    urls = changed_urls(entries, sent)
    out = {
        "sitemap": len(entries),
        "changed": len(urls),
        "never_sent": sum(1 for u in urls if u not in sent),
        "sample": urls[:10],
        "submitted": 0,
        "status": None,
    }
    if not apply or not urls:
        return out
    for start in range(0, len(urls), MAX_PER_REQUEST):
        batch = urls[start:start + MAX_PER_REQUEST]
        result = submit_urls(batch)
        sent.update({u: entries[u] for u in batch})
        cache.set(SENT_KEY, sent, None)
        out["submitted"] += result["count"]
        out["status"] = result["status"]
    return out


def record_sitemap_as_sent(entries: dict | None = None) -> int:
    """Record the sitemap as sent without sending it (a fresh start that
    should not resend every address). Returns the number recorded."""
    from django.core.cache import cache

    if entries is None:
        entries = fetch_sitemap()
    sent = cache.get(SENT_KEY) or {}
    sent.update(entries)
    cache.set(SENT_KEY, sent, None)
    return len(entries)
