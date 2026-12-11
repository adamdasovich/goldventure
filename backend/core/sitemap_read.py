"""Reading the site's own sitemap (2026-12-11, SEO audit B2).

/sitemap.xml has been an index since that day: one child per page template
(frontend/lib/sitemapGroups.ts), at /sitemaps/sitemap/<group>.xml. The
readers here (core/link_check.py and check_page_links, core/social/indexnow.py,
import_guides) parse <loc> and <url> blocks as they always did; `expand`
hands them the children's documents joined, so the index's own <loc>s (the
children's addresses) never read as pages. A plain <urlset> is returned as
it is, so either form of /sitemap.xml works.
"""
import html
import re
from typing import Callable, List, Optional
from urllib.parse import urlsplit

SITEMAP_PATH = '/sitemap.xml'

_INDEX = re.compile(r'<sitemapindex\b', re.I)
_CHILD = re.compile(r'<sitemap>(.*?)</sitemap>', re.I | re.S)
_LOC = re.compile(r'<loc>\s*([^<\s]+)\s*</loc>', re.I)


class SitemapError(Exception):
    """A child sitemap of the index did not load."""


def is_index(xml: str) -> bool:
    return bool(_INDEX.search(xml or ''))


def child_paths(xml: str) -> List[str]:
    """The path of each child an index lists, in its order ([] for a urlset)."""
    if not is_index(xml):
        return []
    paths = []
    for block in _CHILD.findall(xml):
        loc = _LOC.search(block)
        if loc:
            paths.append(urlsplit(html.unescape(loc.group(1))).path)
    return paths


def expand(xml: str, get: Callable[[str], Optional[str]], strict: bool = True) -> str:
    """The page entries of a sitemap as one document.

    A <urlset> comes back unchanged. For an index each child is read with
    `get(path)` (its text, or None when it did not load) and the children
    are joined. A child that did not load raises SitemapError, or with
    strict=False is left out (the caller reports it). An index inside an
    index is not followed: the site writes none.
    """
    if not is_index(xml):
        return xml
    parts = []
    for path in child_paths(xml):
        text = get(path)
        if text is None:
            if strict:
                raise SitemapError(f'{path} did not load')
            continue
        if is_index(text):
            if strict:
                raise SitemapError(f'{path} is itself an index')
            continue
        parts.append(text)
    return '\n'.join(parts)
