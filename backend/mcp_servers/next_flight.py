"""What a Next.js (App Router) page carries in its flight payload.

Such a page ships its data as `self.__next_f.push([1, "..."])` script calls
and draws the page from them. Nicola Mining's site (2026-11-24) puts its
whole news archive there, 362 records each with a slug, a headline, a type
and a date, while the page shows one year of it behind a script-run menu;
and a release's own page has its text there, in an HTML block, with 2,169
characters of menu and ticker as the only text a reader of the markup gets.
The crawler read 2026 alone and 27 of the company's releases had no body.

No Django, no network: text in, records and text out.
"""
import html as html_entities
import json
import re
from datetime import datetime
from typing import Dict, List
from zoneinfo import ZoneInfo

from mcp_servers import asx_announcements

_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,\s*"((?:[^"\\]|\\.)*)"\]\)')
# A flight row that is a block of text: `3f:T1a2b,` then that many bytes.
_TEXT_ROW_RE = re.compile(r'(?:^|\n)[0-9a-f]+:T([0-9a-f]+),')
_DATE_KEYS = ('dateISO', 'publishedAt', 'published_at', 'publishDate', 'date')
_DATE_RE = re.compile(r'^(20\d{2}|19\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])')
# A record's `type` that is not a press release.
NON_RELEASE_TYPES = frozenset({
    'video', 'videos', 'article', 'articles', 'blog', 'interview', 'interviews', 'event', 'events',
    'presentation', 'presentations', 'media', 'podcast', 'webinar', 'in-the-news',
})
# A record's `url` that is an address of a page or a document, not an image.
_ADDRESS_RE = re.compile(r'^(?:/[^/]|https?://)', re.IGNORECASE)
_IMAGE_RE = re.compile(r'\.(?:jpe?g|png|gif|webp|svg|avif|ico)(?:[?#]|$)', re.IGNORECASE)
MAX_RECORD_CHARS = 4000
MIN_ARTICLE_PARAGRAPHS = 3
# Records that carry a number and no address (Copper Fox): how many of the
# page's own links must show the address a number makes before it is trusted.
ID_RECORD_MIN_LINKS = 3
_ID_LINK_RE = re.compile(r'''href=["']([^"'#?\s]*/)(\d{1,12})/?["']''')
_INSTANT_RE = re.compile(r'T\d\d:\d\d.*(?:Z|[+-]\d\d:?\d\d)$')
_RELEASE_TZ = ZoneInfo('America/Toronto')


def flight_text(html) -> str:
    """The page's flight payload, decoded; '' for a page without one."""
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    if not html or '__next_f' not in html:
        return ''
    parts = []
    for chunk in _PUSH_RE.findall(html):
        try:
            parts.append(json.loads('"' + chunk + '"'))
        except ValueError:
            continue
    return ''.join(parts)


def _record_around(text: str, at: int, decoder: json.JSONDecoder):
    """The JSON object that holds position `at`: the nearest `{` before it
    from which an object decodes and reaches past `at`."""
    start = at
    floor = max(0, at - MAX_RECORD_CHARS)
    while True:
        start = text.rfind('{', floor, start)
        if start < 0:
            return None
        try:
            value, end = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if isinstance(value, dict) and end > at:
            return value


def news_records(html) -> List[Dict]:
    """The news items a page's flight payload lists: one dict per record
    that has a headline, an address and a date ({'title', 'href', 'date',
    'type', 'is_release'}), in the payload's order, each address once.
    `is_release` is False for a record whose type names something else (a
    video, an article, an interview), and for one of ASX's forms in a list
    of ASX announcements.

    Three shapes: Nicola's records name a `slug` and give their address as
    `href`; Nex Metals' (2026-11-29, an "AnnouncementTable" of 80 ASX
    announcements, each a PDF) give it as `url` and have no slug, their type
    as `category`; Copper Fox's (2026-12-03) carry a number and no address
    at all (see `_id_records`)."""
    text = flight_text(html)
    if not text:
        return []
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    decoder = json.JSONDecoder()
    found, seen = [], set()
    for anchor, address_key in (('slug', 'href'), ('url', 'url')):
        if f'"{anchor}"' not in text:
            continue
        for match in re.finditer(r'"%s"\s*:\s*"' % anchor, text):
            record = _record_around(text, match.start(), decoder)
            if not record or (address_key == 'url' and 'slug' in record):
                continue
            title, href = record.get('title'), record.get(address_key)
            if not (isinstance(title, str) and title.strip() and isinstance(href, str) and href.strip()):
                continue
            if address_key == 'url' and (not _ADDRESS_RE.match(href) or _IMAGE_RE.search(href)):
                continue
            day = ''
            for key in _DATE_KEYS:
                value = record.get(key)
                if isinstance(value, str) and _DATE_RE.match(value):
                    day = value[:10]
                    break
            if not day or href in seen:
                continue
            seen.add(href)
            kind = record.get('type') if 'type' in record else record.get('category')
            kind = kind.strip().lower() if isinstance(kind, str) else ''
            form = 'asx' in kind and asx_announcements.is_form(title)
            found.append({'title': title.strip(), 'href': href.strip(), 'date': day, 'type': kind,
                          'is_release': kind not in NON_RELEASE_TYPES and not form})
    for record in _id_records(text, html, decoder):
        if record['href'] not in seen:
            seen.add(record['href'])
            found.append(record)
    return found


def _record_day(value: str) -> str:
    """The day a record's date names: the Toronto day of an instant with an
    offset ('2026-06-26T02:46:00+00:00' is the evening of June 25 there, the
    day in the release's own dateline), the date itself otherwise."""
    if _INSTANT_RE.search(value):
        try:
            instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return instant.astimezone(_RELEASE_TZ).date().isoformat()
        except ValueError:
            pass
    return value[:10]


def _id_records(text: str, html: str, decoder: json.JSONDecoder) -> List[Dict]:
    """Records that carry a number, a headline and a `publish_date`, and no
    address: `{"id": 166167, "title": ..., "publish_date":
    "2026-10-28T10:00:00+00:00", "summary": ...}`.

    Copper Fox's rebuilt site (2026-12-03) hands its list component every
    release since 2019 this way, 193 records; the markup shows the current
    year's cards, each linked `/news/<id>`, and the other years sit behind
    buttons. The crawl read the markup, so nothing of 2023 or early 2024
    was on file. A number becomes an address the way the page's own links
    show: ID_RECORD_MIN_LINKS or more of the records must be linked in the
    markup as one prefix followed by their number, and no linked record
    under another prefix. The site's cards print the instant's UTC day;
    the Toronto day is the dateline's (190 of the 191 summaries that give
    one)."""
    if '"publish_date"' not in text or not html:
        return []
    records, order = {}, []
    for match in re.finditer(r'"publish_date"\s*:\s*"', text):
        record = _record_around(text, match.start(), decoder)
        if not record or 'slug' in record:
            continue
        number, title, stamp = record.get('id'), record.get('title'), record.get('publish_date')
        if isinstance(number, bool) or not isinstance(number, (int, str)) or not re.fullmatch(r'\d{1,12}', str(number)):
            continue
        if any(isinstance(record.get(key), str) and record[key].strip() for key in ('href', 'url')):
            continue                   # it has an address of its own: the other shapes
        if not (isinstance(title, str) and title.strip() and isinstance(stamp, str) and _DATE_RE.match(stamp)):
            continue
        if str(number) not in records:
            records[str(number)] = (html_entities.unescape(title).strip(), _record_day(stamp))
            order.append(str(number))
    if len(records) < ID_RECORD_MIN_LINKS:
        return []
    prefixes: Dict[str, set] = {}
    for prefix, number in _ID_LINK_RE.findall(html):
        if number in records:
            prefixes.setdefault(prefix, set()).add(number)
    if len(prefixes) != 1:
        return []                      # no link shows the address, or two ways to make one
    (prefix, linked), = prefixes.items()
    if len(linked) < ID_RECORD_MIN_LINKS:
        return []
    return [{'title': records[number][0], 'href': prefix + number, 'date': records[number][1], 'type': '',
             'is_release': True} for number in order]


def article_html(html) -> str:
    """The longest block of text in the payload that is an article's HTML
    (three paragraphs or more), or ''. A release page keeps its body there."""
    text = flight_text(html)
    if not text or '<p' not in text:
        return ''
    best = ''
    for match in _TEXT_ROW_RE.finditer(text):
        size = int(match.group(1), 16)
        if size <= len(best) or size > 2_000_000:
            continue
        # The length counts bytes; four bytes a character is the most UTF-8 takes.
        block = text[match.end():match.end() + size].encode('utf-8')[:size].decode('utf-8', 'ignore')
        if len(re.findall(r'<p[\s>]', block)) >= MIN_ARTICLE_PARAGRAPHS and len(block) > len(best):
            best = block
    return best
