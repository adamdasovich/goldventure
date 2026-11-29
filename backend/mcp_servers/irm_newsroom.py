"""An announcements list drawn by IRM's newsroom script (2026-11-29, Southern Cross Gold).

Southern Cross Gold's /investor/announcements carries no announcement in its
markup. One element names the list,

    <div data-newsroomurl="https://SXG.live.irmau.com/ShowListPage.aspx?CategoryID=674">

and IRM's Newsroom.js draws it once the page has loaded: the crawler read
nothing there, and none of the company's releases was on file. The list is
plain HTML on IRM's own host, a year at a time, ten rows a page, newest
first:

    https://SXG.live.irmau.com/ShowListPageXml.aspx?CategoryID=674&year=2024&Page=2

    <div class="list-item"><div class="list-date">November 27, 2026</div>
      <div class="list-title"><a class="list-url"
        href="https://SXG.irmau.com/pdf/<uuid>/Platform/ListPage/Change-in-substantial-holding.pdf">
        Change in substantial holding</a></div> ...</div>

with the pager's links naming `Page=N` and the year filter's `year=YYYY`.
Each row is an ASX announcement, so ASX's own forms come with it (a dozen in
one week of November 2026): `is_form` marks them (asx_announcements.is_form).

No Django, no network: a page in, addresses and items out.
"""
import re
from datetime import datetime
from typing import Dict, List
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from mcp_servers import asx_announcements

# A year's list runs to ten pages of ten in a busy year (Southern Cross Gold,
# 2026); a crawl asks for no more than this many pages in all, whichever
# lists its pages name.
MAX_REQUESTS = 40
MAX_PAGES_A_YEAR = 20
_ATTR_RE = re.compile(r'''data-newsroomurl\s*=\s*["']([^"']{10,300})["']''', re.IGNORECASE)
_LIST_PATH_RE = re.compile(r'^/ShowListPage(?:Xml)?\.aspx$', re.IGNORECASE)
_DATE_FORMATS = ('%B %d, %Y', '%b %d, %Y', '%d %B %Y', '%d %b %Y')


def list_urls(html) -> List[str]:
    """The IRM lists a page names (`data-newsroomurl`), each as the address
    of its plain list: https://<host>/ShowListPageXml.aspx?CategoryID=<id>.
    Only an irmau.com host and a list page with a category are taken."""
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    if not html or 'newsroomurl' not in html.lower():
        return []
    out = []
    for value in _ATTR_RE.findall(html):
        parsed = urlparse(value.strip())
        host = (parsed.hostname or '').lower()
        category = (parse_qs(parsed.query).get('CategoryID') or parse_qs(parsed.query).get('categoryid') or [''])[0]
        if parsed.scheme not in ('http', 'https') or not (host == 'irmau.com' or host.endswith('.irmau.com')):
            continue
        if not _LIST_PATH_RE.match(parsed.path or '') or not category.isdigit():
            continue
        address = f"https://{host}/ShowListPageXml.aspx?CategoryID={category}"
        if address not in out:
            out.append(address)
    return out


def page_url(list_url: str, year: int, number: int = 1) -> str:
    """One page of one year of the list."""
    return f"{list_url}&year={int(year)}&Page={int(number)}"


def _day(text: str) -> str:
    text = ' '.join((text or '').split())
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return ''


def items(html) -> List[Dict]:
    """[{'title', 'href', 'date', 'is_form'}] from one page of the list, in
    its order (newest first). A row without a date, a headline or a link is
    left out."""
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    if not html or 'list-item' not in html:
        return []
    out = []
    for row in BeautifulSoup(html, 'html.parser').select('div.list-item'):
        date_el = row.select_one('.list-date')
        link = row.select_one('.list-title a[href]')
        if date_el is None or link is None:
            continue
        day = _day(date_el.get_text(' '))
        title = ' '.join(link.get_text(' ').split())
        href = (link.get('href') or '').strip()
        if not day or not title or not href.lower().startswith(('http://', 'https://')):
            continue
        out.append({'title': title, 'href': href, 'date': day, 'is_form': asx_announcements.is_form(title)})
    return out


def has_page(html, number: int) -> bool:
    """The answer's pager links page `number` of the same year."""
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    return bool(re.search(r'[?&;]Page=%d(?:["\'&]|$)' % int(number), html or '', re.IGNORECASE))
