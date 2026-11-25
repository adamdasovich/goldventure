"""A Duda page whose news list is drawn from one of the site's collections.

Cosa Resources' /news-releases (2026-11-25) sends no release in its markup:
a widget's script asks Duda's runtime for the collection "News Releases"
and draws the cards once the answer is in. The crawler's browser read
usually returned before that, so the page gave nothing (four releases were
stored on one lucky read in October, their category label glued to the
headline) and the newest release on file was ten weeks old.

The collection itself is one plain request away, on the site's own host:

    /rts/collections/public/<site alias>/runtime/collection/<name>/query-data
        ?pageSize=25&pageNumber=0&query=(sortBy:!((direction:desc,field:'<field>')))

It answers {"values": [{"data": {<the site's own field names>},
"page_item_url": "<slug>"}], "page": {"totalPages": 5, ...}}: every release
with its date, 104 of them back to 2022. The alias, the collection's name,
the field it is sorted on and the address a card links to are all in the
page's own script, and that is where they are read from: nothing is guessed.

No Django, no network: a page in, a request's address and its items out.
"""
import re
from typing import Dict, List, Optional
from urllib.parse import quote, urljoin

# An answer carries each release's whole text (Cosa: 1.5 MB for 100), and the
# crawler reads no body past 3 MB.
PAGE_SIZE = 25
_ALIAS_RE = re.compile(r'''SiteAlias\s*:\s*['"]([0-9a-zA-Z]{4,16})['"]''')
_COLLECTION_RE = re.compile(r'''\.data\(\s*['"]([^'"\\]{1,80})['"]\s*\)''')
_ORDER_RE = re.compile(r'''\.orderBy\(\s*['"]([^'"\\]{1,80})['"]''')
# `/news-releases/${article.page_item_url}` or '/news-releases/' + item.page_item_url
_LINK_RE = re.compile(
    r'''[`'"](/[A-Za-z0-9/_-]{0,80})(?:\$\{\s*[\w.]*page_item_url\s*\}|['"]\s*\+\s*[\w.]*page_item_url)''')
_LANGUAGE_RE = re.compile(r'''currentLanguage\s*=\s*['"]([A-Z_]{2,20})['"]''')
_NEWS_NAME_RE = re.compile(r'news|release|press|announcement', re.IGNORECASE)
_DAY_RE = re.compile(r'^(20\d{2}|19\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])')
_TITLE_KEYS = ('title', 'headline', 'name')


def page_spec(html) -> Optional[Dict]:
    """What a page's script says about the collection its list comes from:
    {'alias', 'collection', 'sort_field', 'link_prefix', 'language'}, or None
    when the page is not such a page or leaves one of them unsaid (the sort
    field and the language may be '')."""
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    if not html or 'loadCollectionsAPI' not in html:
        return None
    alias = _ALIAS_RE.search(html)
    names = [name for name in _COLLECTION_RE.findall(html) if _NEWS_NAME_RE.search(name)]
    link = _LINK_RE.search(html)
    if not alias or not names or not link:
        return None
    order = _ORDER_RE.search(html)
    language = _LANGUAGE_RE.search(html)
    return {
        'alias': alias.group(1),
        'collection': names[0],
        'sort_field': order.group(1) if order else '',
        'link_prefix': link.group(1),
        'language': language.group(1) if language else '',
    }


def query_url(page_url: str, spec: Dict, page_number: int = 0) -> str:
    """The address of one page of the collection, newest first when the
    page's script names the field it sorts on."""
    path = f"/rts/collections/public/{spec['alias']}/runtime/collection/{quote(spec['collection'])}/query-data"
    query = f"pageSize={PAGE_SIZE}&pageNumber={page_number}"
    if spec.get('sort_field'):
        query += '&query=' + quote(f"(sortBy:!((direction:desc,field:'{spec['sort_field']}')))", safe='')
    if spec.get('language'):
        query += f"&language={spec['language']}"
    return urljoin(page_url, path) + '?' + query


def _date_of(data: Dict, sort_field: str) -> str:
    value = data.get(sort_field) if sort_field else None
    if isinstance(value, str) and _DAY_RE.match(value):
        return value[:10]
    # No sort field named, or it is not a date: the one field that is called
    # a date and holds one.
    found = [v[:10] for k, v in data.items()
             if 'date' in str(k).lower() and isinstance(v, str) and _DAY_RE.match(v)]
    return found[0] if len(found) == 1 else ''


def items(payload, spec: Dict) -> List[Dict]:
    """The releases one answer lists: {'title', 'href', 'date'} for every
    value that has a headline, a page of its own and a date."""
    values = payload.get('values') if isinstance(payload, dict) else None
    found = []
    for value in values if isinstance(values, list) else []:
        data = value.get('data') if isinstance(value, dict) else None
        slug = value.get('page_item_url') if isinstance(value, dict) else None
        if not isinstance(data, dict) or not isinstance(slug, str) or not slug.strip():
            continue
        by_name = {str(k).strip().lower(): v for k, v in data.items()}
        title = next((by_name[k] for k in _TITLE_KEYS if isinstance(by_name.get(k), str) and by_name[k].strip()), '')
        day = _date_of(data, spec.get('sort_field', ''))
        if not title or not day:
            continue
        found.append({'title': ' '.join(title.split()), 'href': spec['link_prefix'] + slug.strip().lstrip('/'),
                      'date': day})
    return found


def total_pages(payload) -> int:
    page = payload.get('page') if isinstance(payload, dict) else None
    try:
        return int(page.get('totalPages')) if isinstance(page, dict) else 1
    except (TypeError, ValueError):
        return 1
