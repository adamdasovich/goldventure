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
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

USER_AGENT = 'JMI-link-check/1.0 (the site reading its own links; core/link_check.py)'
ROW_LINKS = 3
LIST_FROM = 25
FAMILY_SAMPLE = 2
PAUSE_SECONDS = 0.05
TIMEOUT_SECONDS = 45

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


def page_links(html: str, host: str) -> List[str]:
    """Distinct internal paths linked from a page's HTML, in page order."""
    seen, out = set(), []
    for m in _HREF.finditer(html or ''):
        path = clean_path(m.group(1) if m.group(1) is not None else m.group(2), host)
        if path and path not in seen:
            seen.add(path)
            out.append(path)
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
    seconds: float = 0.0
    stopped_early: bool = False

    @property
    def ok(self) -> bool:
        return not self.broken and not self.pages_failed

    def lines(self, redirects: bool = True) -> List[str]:
        out = [f'{self.pages_read} pages read on {self.base}, {self.links_asked} distinct links asked for '
               f'({self.rows_skipped} rows of long lists left out), '
               f'{self.seconds:.0f} s: {len(self.broken)} broken, {len(self.pages_failed)} pages that did '
               f'not open, {len(self.redirects)} redirects.']
        if self.stopped_early:
            out.append('Stopped at the time limit: the rest was not read.')
        for path, status, detail in self.pages_failed:
            out.append(f'  PAGE {status or "no answer"} {path}  {detail}'.rstrip())
        for path, status, detail, page in self.broken:
            out.append(f'  BROKEN {status or "no answer"} {path}  (linked on {page})  {detail}'.rstrip())
        if redirects:
            for path, status, target, page in self.redirects:
                out.append(f'  redirect {status} {path} -> {target}  (linked on {page})')
        return out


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
        pages = pick_pages(sitemap_paths(xml, host))

    asked: Dict[str, int] = {}
    to_open = set(pages)        # a linked page that is read anyway is not asked for twice
    for page in pages:
        if out_of_time():
            report.stopped_early = True
            break
        status, html = fetch(page, True)
        asked.setdefault(page, status)
        if status != 200:
            report.pages_failed.append((page, status, html if status in (0, 301, 302, 307, 308) else ''))
            continue
        report.pages_read += 1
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
    report.seconds = time.monotonic() - started
    return report
