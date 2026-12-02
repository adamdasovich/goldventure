"""A news list drawn by a site's `<news-list>` component from its own web API (2026-11-29, Altiplano Metals).

apnmetals.com is a ProcessWire site whose news page holds an empty
`<news-list></news-list>` element; a Vue component in the site's app.js
asks `/webapi/news/list/` for the releases and draws ten a page. Every older
page of the site (/news/2025/, /news/page2) draws the same list from the same
answer whatever its address names, so the crawler's archive walk read the
newest twenty and nothing before October 2025.

The answer is every release the site has, in one piece (213 for Altiplano,
back to 2017, 78 KB):

    {"news": {"data": [{"id": 10059, "title": "Altiplano Announces Results of ...",
                        "url": "/news/altiplano-announces-results-of-annual-general-and-special-meeting/",
                        "publishFrom": "November 23, 2026", "year": "2026", "attachments": null}, ...]}}

Read only for a page carrying the component; an answer of any other shape
gives nothing.

No Django, no network: a page in, the address and the items out.
"""
import re
from datetime import datetime
from typing import Dict, List
from urllib.parse import urljoin

ENDPOINT = '/webapi/news/list/'
# The element as the server sends it, or the template the page's <body>
# names, which is all that is left of it once Vue has drawn the list: the
# crawler reads the browser's copy, where `<news-list>` is gone.
#
# The template alone is weak: it is the agency's ProcessWire template name,
# and Viva Gold, Velocity, Faraday and fourteen more of its sites carry it
# on a list the server sends whole, with no web API (404 to the daily
# crawl of 2026-11-30 and 2026-12-01). In the browser's copy the two look
# alike, so the template counts only when the caller says so (a history
# crawl, where the whole archive is what the API adds).
_ELEMENT_RE = re.compile(r'<news-list[\s>/]', re.IGNORECASE)
_TEMPLATE_RE = re.compile(r'<body[^>]*\sdata-template\s*=\s*["\']news-list["\']', re.IGNORECASE)
_DATE_FORMATS = ('%B %d, %Y', '%b %d, %Y', '%d %B %Y', '%Y-%m-%d')


def list_url(html, page_url: str, template_counts: bool = True) -> str:
    """The web API address a page's `<news-list>` component reads, on the
    page's own host, or '' for a page without the component (neither the
    element nor, when `template_counts`, `<body data-template="news-list">`)."""
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    if not html:
        return ''
    if not (_ELEMENT_RE.search(html) or (template_counts and _TEMPLATE_RE.search(html))):
        return ''
    return urljoin(page_url, ENDPOINT)


def _day(value) -> str:
    text = ' '.join(str(value or '').split())
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return ''


def items(payload) -> List[Dict]:
    """[{'title', 'href', 'date'}] from the answer, in its order (newest
    first). A record without a headline, an address or a date is left out."""
    news = payload.get('news') if isinstance(payload, dict) else None
    data = news.get('data') if isinstance(news, dict) else None
    out = []
    for record in data if isinstance(data, list) else []:
        if not isinstance(record, dict):
            continue
        title = ' '.join(str(record.get('title') or '').split())
        href = str(record.get('url') or '').strip()
        day = _day(record.get('publishFrom'))
        if title and href and day:
            out.append({'title': title, 'href': href, 'date': day})
    return out
