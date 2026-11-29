"""An ASX-listed company read from ASX's own public announcements feed (2026-11-29, Jindalee Lithium).

Jindalee's news moved to an InvestorHub site behind Vercel's bot challenge (a
proof-of-work page the crawler cannot pass), and its old /news/all answers
404: nothing of Jindalee's was on file. ASX publishes each company's newest
announcements as JSON:

    GET https://asx.api.markitdigital.com/asx-research/1.0/companies/<code>/announcements
        -> {"data": {"items": [{"date": "2026-11-18T03:05:32.000Z", "headline": "...",
                                "documentKey": "2924-03163231-6A1355609", "announcementType": "...",
                                "isPriceSensitive": false}, ...]}}

It answers the newest five whatever is asked for (count, page and the
markets search were tried): enough for a daily read to keep a company current,
no history. Each announcement is stored at the PDF address ASX's own site
links (the file endpoint with the public access token its pages carry), and
dated on Sydney's calendar, where it was lodged.

Used only for a company whose news_url is the feed's address: the crawler
then reads the feed and nothing else.

No Django, no network: an address or an answer in, items out.
"""
import html as html_lib
import re
from datetime import datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

FEED_RE = re.compile(r"^https://asx\.api\.markitdigital\.com/asx-research/1\.0/companies/([a-z0-9]{3,6})/announcements/?$",
                     re.IGNORECASE)
FILE_URL = ("https://cdn-api.markitdigital.com/apiman-gateway/ASX/asx-research/1.0/file/{key}"
            "?access_token=83ff96335c2d45a094df02a206a39ff4")
_KEY_RE = re.compile(r"^[0-9A-Za-z-]{8,40}$")
SYDNEY = ZoneInfo("Australia/Sydney")


def feed_code(url) -> Optional[str]:
    """The ASX code when `url` is a company's announcements feed, else None."""
    m = FEED_RE.match((url or "").strip())
    return m.group(1).lower() if m else None


def items(payload) -> List[Dict]:
    """[{'title', 'href', 'date', 'type'}] from one answer, newest first."""
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    out = []
    for item in (data or {}).get("items") or []:
        key = str(item.get("documentKey") or "")
        title = html_lib.unescape(str(item.get("headline") or "")).strip()
        stamp = str(item.get("date") or "")
        if not _KEY_RE.match(key) or not title or not stamp:
            continue
        try:
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        out.append({"title": title, "href": FILE_URL.format(key=key),
                    "date": moment.astimezone(SYDNEY).strftime("%Y-%m-%d"),
                    "type": str(item.get("announcementType") or "")})
    return out
