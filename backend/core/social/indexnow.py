"""IndexNow: tell Bing (and the engines that share its feed) a URL changed.

Bing's equivalent of Google's "Request indexing", but a protocol: POST a
list of URLs with a key that is also served as a text file at the site root,
and the engine crawls them within minutes rather than on its own schedule.
Bing showed three times Google's clicks in the first three months, so this
is worth the twenty lines.

The key is not a secret; its only job is to prove the submitter controls
the host, which the key file at https://{host}/{key}.txt establishes.
"""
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


def sitemap_urls() -> list[str]:
    """Every <loc> in the live sitemap."""
    r = requests.get(f"https://{HOST}/sitemap.xml", timeout=60)
    r.raise_for_status()
    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
