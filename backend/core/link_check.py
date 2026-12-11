"""
Do the links on the site's own pages answer? (2026-12-09)

Four glossary links typed into two new guides answered 404 for about two
hours on 2026-12-09 (`/glossary/qualified-person-qp`, a category page
written without `/category/`). Nothing read a page's links: deploy.sh checks
five pages' scripts and stylesheets, the unit tests read source, the mobile
suite measures layout. This module reads the sitemap, opens the pages a
person wrote (guides, hubs, tool pages, reports, published answers, the
static pages) and asks for every internal address they link, once each.

What is read:

- **Pages.** Every sitemap address except the members of a *data family*:
  one template drawn for each row of a table (a company's profile, its news
  archive and project pages, an insider's page, a glossary term, a service
  firm, a week's report). Of each family the first and the last address in
  the sitemap are read, so a link the template itself carries is still seen.
- **Links.** Every `<a href>` on those pages that points at this site, the
  query string and fragment left off. More than `LIST_FROM` links into one
  data family on one page are the rows of a list (the companies of a
  commodity page, the glossary's index): the first `ROW_LINKS` are asked
  for and the rest counted as skipped. Every other link is asked for,
  the glossary terms a guide cites and the companies a published answer
  names among them.
- **The answer.** 200 is fine. A redirect is listed apart and is not a
  fault (a renamed company's old address). Anything else (404, 410, a 5xx,
  no answer) is a broken link, named with the first page that carries it.
- **Anchors** (the same evening). A link that ends in `#section`, to its
  own page or another, wants an element with that id in the target's HTML
  as the server sends it. Of 356 distinct anchors on the pages read that
  day two had none: a guide's `/glossary#mineral-resource` (the term has a
  page of its own) and an old weekly report's nav link to a section it does
  not have. A target the run does not open anyway is opened for its ids,
  `FRAGMENT_PAGES` of them at most (none was needed that day).
- **Addresses only this machine can open.** A link to `localhost`, a
  loopback or a private address is a fault whatever it answers here, and is
  never asked for: 31 "PDF" links on /reports/weekly read
  `http://localhost:8000/...`, the API's own idea of its address, for every
  reader (found the same evening by counting the links that leave the site).

What is not read, counted on 2026-12-09 before deciding: the links that
leave the site were 1,031 addresses on 307 hosts, all but a handful the
companies' own release pages (490 on /news alone), which the crawl and the
body fetch read every day; the pages a person wrote link out three times
(creativecommons.org, db-ip.com, sedi.ca). Nor the links in emails, which
are built in Python from routes the sitemap also lists.

One request at a time, a short pause between them, no redirect followed,
the body of a linked page not read past its first bytes. It writes nothing
and stores nothing. `manage.py check_page_links` prints the report and exits
1 on a broken link; deploy.sh runs it after a deploy (a warning, never a
rollback); `tasks_link_check.check_page_links_task` runs it weekly and mails
ADMIN_EMAIL only when something is broken.
"""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple
from urllib.parse import unquote, urlsplit

USER_AGENT = 'JMI-link-check/1.0 (the site reading its own links; core/link_check.py)'
ROW_LINKS = 3
LIST_FROM = 25
FAMILY_SAMPLE = 2
PAUSE_SECONDS = 0.05
TIMEOUT_SECONDS = 45
# Pages opened only because a link names an anchor on them.
FRAGMENT_PAGES = 25

# One template, many rows. Order matters: the first pattern that matches names
# the family. A hub (`/insiders`, `/insiders/people`, `/glossary`, `/glossary/category/<x>`,
# `/services`, `/services/<category-slug>`) is a page in its own right.
DATA_FAMILIES: Tuple[Tuple[str, re.Pattern], ...] = (
    ('company project', re.compile(r'^/companies/\d[^/]*/projects/[^/]+$')),
    ('company news archive', re.compile(r'^/companies/\d[^/]*/news$')),
    ('company page', re.compile(r'^/companies/\d[^/]*(/[^/]+)?$')),
    ('insider', re.compile(r'^/insiders/people/[^/]+$')),
    ('glossary term', re.compile(r'^/glossary/(?!category(/|$))[^/]+$')),
    ('service firm', re.compile(r'^/services/\d[^/]*$')),
    ('weekly report', re.compile(r'^/reports/weekly/\d{4}-\d{2}-\d{2}$')),
    ('weekly roundup', re.compile(r'^/reports/financings/\d{4}-\d{2}-\d{2}$')),
    ('release record', re.compile(r'^/release-record/\d+$')),
    ('receipt', re.compile(r'^/investor-tools/dilution-tracker/receipt/\d+$')),
)

# Never asked for: files and endpoints a link check has no business
# triggering (a logout, a download that builds a file).
SKIP_LINK = re.compile(r'^/(_next/|api/(?!indexes/[a-z-]+/csv/|reports/financings/monthly/[^/]+/csv/)|cdn-cgi/)')

_HREF = re.compile(r'<a\b[^>]*?\bhref\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.I)
_LOC = re.compile(r'<loc>\s*([^<\s]+)\s*</loc>', re.I)
# What a `#fragment` can land on: an element's id, or the name of an old
# style anchor. Read wide (a form field's name counts): a miss is the fault.
_ANCHOR = re.compile(r'\b(?:id|name)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.I)
_LOCAL_HOST = re.compile(
    r'^(?:localhost|0\.0\.0\.0|::1|127(?:\.\d+){3}|10(?:\.\d+){3}|192\.168(?:\.\d+){2}'
    r'|172\.(?:1[6-9]|2\d|3[01])(?:\.\d+){2})$', re.I)


def family_of(path: str) -> Optional[str]:
    for name, pattern in DATA_FAMILIES:
        if pattern.match(path):
            return name
    return None


def clean_path(href: str, host: str) -> Optional[str]:
    """The site path an href points at, or None when it leaves the site or
    is not a page (mailto:, tel:, javascript:, a bare fragment)."""
    href = (href or '').strip().replace('&amp;', '&')
    if not href or href.startswith(('#', 'mailto:', 'tel:', 'javascript:', 'data:')):
        return None
    if href.startswith('//'):
        href = 'https:' + href
    if href.startswith(('http://', 'https://')):
        parts = urlsplit(href)
        if parts.netloc.lower().removeprefix('www.') != host.lower().removeprefix('www.'):
            return None
        path = parts.path or '/'
    elif href.startswith('/'):
        path = urlsplit(href).path or '/'
    else:
        return None        # a relative address: none is written on this site
    if len(path) > 1:
        path = path.rstrip('/') if not path.startswith('/api/') else path
    return path or '/'


def _hrefs(html: str) -> Iterator[str]:
    for m in _HREF.finditer(html or ''):
        yield (m.group(1) if m.group(1) is not None else m.group(2)).strip().replace('&amp;', '&')


def page_links(html: str, host: str) -> List[str]:
    """Distinct internal paths linked from a page's HTML, in page order."""
    seen, out = set(), []
    for href in _hrefs(html):
        path = clean_path(href, host)
        if path and path not in seen:
            seen.add(path)
            out.append(path)
    return out


def local_address(href: str) -> bool:
    """True for an address only the serving machine can open: localhost, a
    loopback or a private network address."""
    href = (href or '').strip()
    if href.startswith('//'):
        href = 'https:' + href
    if not href.startswith(('http://', 'https://')):
        return False
    try:
        name = (urlsplit(href).hostname or '').lower()
    except ValueError:
        return False
    return bool(_LOCAL_HOST.match(name)) or name.endswith(('.localhost', '.local', '.internal'))


def page_local_links(html: str) -> List[str]:
    """Distinct links on a page to an address only this machine can open."""
    seen, out = set(), []
    for href in _hrefs(html):
        if local_address(href) and href not in seen:
            seen.add(href)
            out.append(href)
    return out


def page_anchors(html: str) -> Set[str]:
    """Every id (and anchor name) in a page's HTML."""
    return {m.group(1) if m.group(1) is not None else m.group(2) for m in _ANCHOR.finditer(html or '')}


def page_fragments(html: str, host: str, page: str) -> List[Tuple[str, str]]:
    """Distinct (target path, fragment) of the links on `page` that name an
    anchor, on the page itself or on another page of the site. A text
    fragment (`#:~:text=`) names no element and is left out."""
    seen, out = set(), []
    for href in _hrefs(html):
        before, mark, fragment = href.partition('#')
        fragment = unquote(fragment)
        if not mark or not fragment or fragment.startswith(':~:'):
            continue
        target = page if (not before or before.startswith('?')) else clean_path(before, host)
        if not target or SKIP_LINK.match(target):
            continue
        key = (target, fragment)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def sitemap_paths(xml: str, host: str) -> List[str]:
    out, seen = [], set()
    for m in _LOC.finditer(xml or ''):
        path = clean_path(m.group(1), host)
        if path and path not in seen:
            seen.add(path)
            out.append(path)
    return out


def pick_pages(paths: Iterable[str], sample: int = FAMILY_SAMPLE) -> List[str]:
    """The pages to open: every address outside the data families, and of
    each family its first and last `sample` addresses between them."""
    own: List[str] = []
    families: Dict[str, List[str]] = {}
    for p in paths:
        fam = family_of(p)
        if fam is None:
            own.append(p)
        else:
            families.setdefault(fam, []).append(p)
    for members in families.values():
        if len(members) <= sample:
            own.extend(members)
        else:
            head = (sample + 1) // 2
            own.extend(members[:head] + members[len(members) - (sample - head):])
    return own


def links_to_ask(links: Iterable[str], rows: int = ROW_LINKS, list_from: int = LIST_FROM) -> Tuple[List[str], int]:
    """A page's links less the rows of its lists, and how many were left
    out. More than `list_from` links into one data family on one page is a
    list (the companies of a commodity page, the glossary's index): its
    first `rows` are asked for. Fewer are links somebody wrote (the glossary
    terms a guide cites, the companies an answer names) and all are asked
    for: the four links that started this were of that kind."""
    links = [p for p in links if not SKIP_LINK.match(p)]
    per_family: Dict[str, int] = {}
    for path in links:
        fam = family_of(path)
        if fam is not None:
            per_family[fam] = per_family.get(fam, 0) + 1
    taken: Dict[str, int] = {}
    ask, skipped = [], 0
    for path in links:
        fam = family_of(path)
        if fam is not None and per_family[fam] > list_from:
            taken[fam] = taken.get(fam, 0) + 1
            if taken[fam] > rows:
                skipped += 1
                continue
        ask.append(path)
    return ask, skipped


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http_fetch(base: str) -> Callable[[str, bool], Tuple[int, str]]:
    """(path, want_body) -> (status, body or redirect target). Never raises."""
    opener = urllib.request.build_opener(_NoRedirect)

    def fetch(path: str, want_body: bool) -> Tuple[int, str]:
        req = urllib.request.Request(base.rstrip('/') + path, headers={'User-Agent': USER_AGENT})
        try:
            with opener.open(req, timeout=TIMEOUT_SECONDS) as r:
                body = r.read().decode('utf-8', 'replace') if want_body else ''
                if not want_body:
                    r.read(1)
                return r.status, body
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get('Location', '') or ''
        except Exception as e:  # noqa: BLE001 - a refused connection is a finding, not a crash
            return 0, f'{type(e).__name__}: {e}'[:120]
    return fetch


@dataclass
class Report:
    base: str
    pages_read: int = 0
    pages_failed: List[Tuple[str, int, str]] = field(default_factory=list)
    links_asked: int = 0
    rows_skipped: int = 0
    broken: List[Tuple[str, int, str, str]] = field(default_factory=list)      # path, status, detail, on page
    redirects: List[Tuple[str, int, str, str]] = field(default_factory=list)
    missing_anchors: List[Tuple[str, str, str]] = field(default_factory=list)   # path, fragment, on page
    local: List[Tuple[str, str]] = field(default_factory=list)                  # href, on page
    anchors_read: int = 0
    anchors_unread: int = 0
    seconds: float = 0.0
    stopped_early: bool = False

    @property
    def ok(self) -> bool:
        return not (self.broken or self.pages_failed or self.missing_anchors or self.local)

    def lines(self, redirects: bool = True) -> List[str]:
        out = [f'{self.pages_read} pages read on {self.base}, {self.links_asked} distinct links asked for '
               f'({self.rows_skipped} rows of long lists left out), '
               f'{self.seconds:.0f} s: {len(self.broken)} broken, {len(self.pages_failed)} pages that did '
               f'not open, {len(self.redirects)} redirects; {self.anchors_read} anchors read, '
               f'{len(self.missing_anchors)} missing; {len(self.local)} links to an address only this '
               f'machine can open.']
        if self.stopped_early:
            out.append('Stopped at the time limit: the rest was not read.')
        if self.anchors_unread:
            out.append(f'{self.anchors_unread} anchors not read: their pages are not among the ones opened '
                       f'and the limit of {FRAGMENT_PAGES} more was reached.')
        for path, status, detail in self.pages_failed:
            out.append(f'  PAGE {status or "no answer"} {path}  {detail}'.rstrip())
        for path, status, detail, page in self.broken:
            out.append(f'  BROKEN {status or "no answer"} {path}  (linked on {page})  {detail}'.rstrip())
        for path, fragment, page in self.missing_anchors:
            out.append(f'  ANCHOR {path}#{fragment}  (linked on {page})  no element with that id in the page as served')
        for href, page in self.local:
            out.append(f'  LOCAL {href}  (linked on {page})  only the server itself can open this address')
        if redirects:
            for path, status, target, page in self.redirects:
                out.append(f'  redirect {status} {path} -> {target}  (linked on {page})')
        return out


def read_children(xml: str, fetch: Callable[[str, bool], Tuple[int, str]],
                  report: Optional['Report'] = None) -> str:
    """The sitemap's page entries: /sitemap.xml is an index of one sitemap
    per template since 2026-12-11 (core/sitemap_read.py). A child that does
    not open is put on the report's failed pages and left out."""
    from core.sitemap_read import expand

    def get(path: str) -> Optional[str]:
        status, text = fetch(path, True)
        if status != 200:
            if report is not None:
                report.pages_failed.append((path, status, text if status == 0 else ''))
            return None
        return text

    return expand(xml, get, strict=False)


def run(base: str, pages: Optional[List[str]] = None,
        fetch: Optional[Callable[[str, bool], Tuple[int, str]]] = None,
        pause: float = PAUSE_SECONDS, max_seconds: Optional[float] = None) -> Report:
    """Read the pages (the sitemap's own choice when `pages` is None) and
    ask for each distinct link once."""
    host = urlsplit(base).netloc
    fetch = fetch or http_fetch(base)
    report = Report(base=base.rstrip('/'))
    started = time.monotonic()

    def out_of_time() -> bool:
        return max_seconds is not None and time.monotonic() - started > max_seconds

    if pages is None:
        status, xml = fetch('/sitemap.xml', True)
        if status != 200:
            report.pages_failed.append(('/sitemap.xml', status, xml if status == 0 else ''))
            report.seconds = time.monotonic() - started
            return report
        pages = pick_pages(sitemap_paths(read_children(xml, fetch, report), host))

    asked: Dict[str, int] = {}
    to_open = set(pages)        # a linked page that is read anyway is not asked for twice
    anchors: Dict[str, Optional[Set[str]]] = {}        # page -> its ids (None: it did not open)
    wanted: Dict[Tuple[str, str], str] = {}            # (target, fragment) -> first page that links it
    local_seen: Set[str] = set()
    for page in pages:
        if out_of_time():
            report.stopped_early = True
            break
        status, html = fetch(page, True)
        asked.setdefault(page, status)
        if status != 200:
            anchors[page] = None
            report.pages_failed.append((page, status, html if status in (0, 301, 302, 307, 308) else ''))
            continue
        report.pages_read += 1
        anchors[page] = page_anchors(html)
        for key in page_fragments(html, host, page):
            wanted.setdefault(key, page)
        for href in page_local_links(html):
            if href not in local_seen:
                local_seen.add(href)
                report.local.append((href, page))
        links, skipped = links_to_ask(page_links(html, host))
        report.rows_skipped += skipped
        for path in links:
            if path in asked or path in to_open:
                continue
            if out_of_time():
                report.stopped_early = True
                break
            code, detail = fetch(path, False)
            asked[path] = code
            report.links_asked += 1
            if code == 200:
                pass
            elif code in (301, 302, 303, 307, 308):
                report.redirects.append((path, code, detail, page))
            else:
                report.broken.append((path, code, detail if code == 0 else '', page))
            if pause:
                time.sleep(pause)

    # Anchors: the target's ids are in hand when the run opened it; another
    # target is opened for them, a few at most. A target that did not answer
    # 200 is already a broken link or a redirect in the lists above.
    extra = 0
    for (target, fragment), page in wanted.items():
        if target not in anchors:
            if asked.get(target, 200) != 200:
                continue
            if report.stopped_early or extra >= FRAGMENT_PAGES or out_of_time():
                report.anchors_unread += 1
                continue
            code, html = fetch(target, True)
            extra += 1
            anchors[target] = page_anchors(html) if code == 200 else None
            if pause:
                time.sleep(pause)
        ids = anchors[target]
        if ids is None:
            continue
        report.anchors_read += 1
        if fragment not in ids:
            report.missing_anchors.append((target, fragment, page))
    report.seconds = time.monotonic() - started
    return report
