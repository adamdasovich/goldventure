"""Show me the receipts: one click from a claim in an answer to the passage
it came from (the "Socrates Personality Layer" doc, section 7; 2026-12-04).

How it is built. The doc named two ways: markers the model writes
("[[c:12345]]", stripped from the stream) or the Claude API's own citations
on search-result content. The API's were chosen after its docs were read and
both forms were asked on production (2026-12-04, four questions each way):

- A tool result goes to the model as `search_result` blocks with citations
  enabled: every quoted passage (a release body, report content, anything
  the tools wrap in <source>) as its own result, split into paragraph
  blocks, and the rest of the result as one more, its scalar fields first
  and every row of every list of rows as a block of its own. A tool result
  that holds one search_result may hold nothing else, which is why the
  structured part rides in one too.
- The model's answer then comes back as text blocks, and a block that draws
  on what it was handed carries `search_result_location` citations: which
  result, which blocks, and their text. The API builds them, so a citation
  can only point at something this answer's own tools returned: nothing has
  to be validated against invented ids, and nothing is added to the prompt.
- Measured: the same tools, the same time (16 s against 18 s on the first
  pair), about 1% more prompt tokens, the cited text not billed. A sentence
  drawn from a release pointed at its paragraph every time. A row was cited
  once rows were blocks of their own. Not cited: a markdown table, and the
  result of a tool that computes (the liquidity screen): about half the
  spans that hold a figure. Those get no marker; `uncited` counts them.

What a receipt is. One per cited span of the answer, numbered in order:
where the marker stands in the answer's text (`at`, a character offset) and
one reference per source cited, of four kinds (the doc's fallback table):

  passage   the cited paragraphs, shown with the passage around them. Kept
            only when a figure of the claim is in the cited text, or the
            claim has no figure of its own (a quoted statement).
  document  the model cited the document, and the claim's figures are not
            in the paragraphs it pointed at: "From this document", no
            passage shown. (The doc: "a marker is shown only if the passage
            contains the figure".)
  record    a row of the platform's own tables: "From the record", with the
            row's own source (the round's release, the filing) when the row
            names one, else what the tool call listed as evidence.
  computed  a figure a tool worked out: "Computed", with the tool's page.

Page numbers: no document chunk on file has one (0 of 456,399 on
2026-12-04; the GPU worker chunks the converter's markdown, which has no
pages), so a PDF opens at the document. An HTML release opens at the passage
through a text fragment.

SOCRATES_RECEIPTS=0 in the server's .env serves tool results as the JSON
string they were before (gunicorn reload; Celery for the Saturday re-ask).
"""
import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

FOLLOW_UP_MARKER = "[[follow-up]]"

# A <source>-wrapped string shorter than this stays in the structured part.
MIN_PASSAGE_CHARS = 200
MAX_BLOCKS_PER_PASSAGE = 120
MAX_ROW_BLOCKS = 150
MAX_RECEIPTS = 60
MAX_REFS = 3
QUOTE_CHARS = 700
CONTEXT_CHARS = 280

LABELS = {'passage': '', 'document': 'From this document', 'record': 'From the record', 'computed': 'Computed'}

_SOURCE_RE = re.compile(r'^<source(?P<attrs>[^>]*)>\n(?P<body>.*)\n</source>$', re.S)
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_KEY_RE = re.compile(r'^([PT]\d+):')
_SENTENCE_RE = re.compile(r'(?<=[.!?])(\s+)(?=[A-Z0-9"“(\[])')
_NUMBER_RE = re.compile(r'(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?')

# Where a row of the platform's tables names its own source.
_ROW_URL_KEYS = ('press_release_url', 'release_url', 'source_url', 'url', 'file_url', 'sedi_url', 'link')
_DATE_KEYS = ('date', 'release_date', 'document_date', 'report_date', 'published', 'source_date', 'filing_date')
_PAGE_KEYS = ('page_number', 'page')
_SECTION_KEYS = ('section_title', 'section', 'heading')


def enabled() -> bool:
    """On unless SOCRATES_RECEIPTS is 0 in the environment."""
    return os.getenv("SOCRATES_RECEIPTS", "1").strip().lower() not in ("0", "false", "no", "off")


def _json(value) -> str:
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return str(value)


def passage_blocks(text: str, limit: int = MAX_BLOCKS_PER_PASSAGE) -> List[str]:
    """A passage as blocks that join back to it exactly: its paragraphs, a
    long paragraph by sentences, never more than `limit` (the smallest
    neighbours are joined until it fits). A block is what one citation can
    point at, so a figure's sentence should stand in a block of its own."""
    blocks: List[str] = []
    for part in re.split(r'(\n\s*\n)', text):
        if not part:
            continue
        if not part.strip():
            if blocks:
                blocks[-1] += part
            else:
                blocks.append(part)
            continue
        if len(part) <= 500:
            blocks.append(part)
            continue
        held = ''
        for piece in _SENTENCE_RE.split(part):
            held += piece
            if piece.strip() and len(held) >= 160:
                blocks.append(held)
                held = ''
        if held:
            if blocks and not held.strip():
                blocks[-1] += held
            else:
                blocks.append(held)
    # A block of white space alone cannot be sent: fold it into a neighbour.
    folded: List[str] = []
    for block in blocks:
        if folded and (not block.strip() or not folded[-1].strip()):
            folded[-1] += block
        else:
            folded.append(block)
    blocks = folded or [text]
    while len(blocks) > limit:
        i = min(range(len(blocks) - 1), key=lambda k: len(blocks[k]) + len(blocks[k + 1]))
        blocks[i:i + 2] = [blocks[i] + blocks[i + 1]]
    return blocks


def _is_rows(value) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(x, dict) for x in value)


def structured_blocks(rest: Dict) -> Tuple[List[str], Dict[int, Dict]]:
    """The structured part of a tool result as blocks, and the row each
    row-block came from: the scalar fields (hints and counts among them)
    first, then every row of every list of rows as its own block, named by
    its place ("financings[0]: {...}"). Rows past MAX_ROW_BLOCKS share the
    last block."""
    head: Dict[str, Any] = {}
    rows: List[Tuple[str, Any]] = []
    for key, value in rest.items():
        if _is_rows(value):
            rows += [(f"{key}[{i}]", row) for i, row in enumerate(value)]
        elif isinstance(value, dict) and any(_is_rows(v) for v in value.values()):
            inner = {}
            for k2, v2 in value.items():
                if _is_rows(v2):
                    rows += [(f"{key}.{k2}[{i}]", row) for i, row in enumerate(v2)]
                else:
                    inner[k2] = v2
            if inner:
                head[key] = inner
        else:
            head[key] = value
    texts: List[str] = []
    row_at: Dict[int, Dict] = {}
    if head or not rows:
        texts.append(_json(head))
    kept, spill = rows[:MAX_ROW_BLOCKS], rows[MAX_ROW_BLOCKS:]
    for name, row in kept:
        row_at[len(texts)] = row
        texts.append(f"{name}: {_json(row)}")
    if spill:
        texts.append("\n".join(f"{name}: {_json(row)}" for name, row in spill))
    return texts, row_at


def _first(mapping: Optional[Dict], keys: Iterable[str]):
    for key in keys:
        value = (mapping or {}).get(key)
        if value not in (None, '', [], {}):
            return value
    return None


class ReceiptBook:
    """What one answer's tools handed the model, kept so that a citation can
    be read back: one book per answer, filled as each tool result is
    serialised, in the order the results are sent."""

    def __init__(self):
        self.entries: Dict[str, Dict] = {}
        self._passages = 0
        self._calls = 0

    def serialize(self, tool_name: str, result: Any, sources: Optional[List[Dict]] = None):
        """The `content` of a tool_result: search_result blocks for a dict
        with no error, the JSON string as before for anything else. Never
        raises: a result that cannot be laid out goes as its JSON."""
        fallback = _json(result)
        if not isinstance(result, dict) or result.get('error'):
            return fallback
        try:
            return self._blocks(tool_name, result, sources or [])
        except Exception:  # the answer matters more than its receipts
            import logging
            logging.getLogger(__name__).exception("[RECEIPTS] could not lay out the result of %s", tool_name)
            return fallback

    def _blocks(self, tool_name: str, result: Dict, sources: List[Dict]) -> List[Dict]:
        self._calls += 1
        call = self._calls
        passages: List[Dict] = []

        def walk(value, parent=None):
            if isinstance(value, str):
                found = _SOURCE_RE.match(value)
                if found and len(found.group('body')) >= MIN_PASSAGE_CHARS:
                    attrs = dict(_ATTR_RE.findall(found.group('attrs')))
                    self._passages += 1
                    key = f"P{self._passages}"
                    passages.append({
                        'key': key, 'kind': 'passage', 'tool': tool_name, 'call': call,
                        'title': attrs.get('title') or _first(parent, ('title', 'document_title', 'headline')) or '',
                        'url': attrs.get('url') or _first(parent, _ROW_URL_KEYS) or '',
                        'date': str(_first(parent, _DATE_KEYS) or ''),
                        'page': _first(parent, _PAGE_KEYS),
                        'section': str(_first(parent, _SECTION_KEYS) or ''),
                        'blocks': passage_blocks(found.group('body')),
                    })
                    return f"[passage {key}: its text follows as its own search result]"
                return value
            if isinstance(value, dict):
                return {k: walk(v, value) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v, parent) for v in value]
            return value

        rest = walk(result)
        texts, row_at = structured_blocks(rest)
        record_key = f"T{call}"
        self.entries[record_key] = {
            'key': record_key, 'kind': 'record', 'tool': tool_name, 'call': call,
            'blocks': texts, 'rows': row_at,
            'links': [s for s in sources if s and s.get('kind') != 'checked' and s.get('url')],
            'checked': next((s.get('title') for s in sources if s and s.get('kind') == 'checked'), ''),
        }
        out = [{
            'type': 'search_result', 'source': f"records:{record_key}",
            'title': f"{record_key}: the platform's own records ({tool_name})",
            'content': [{'type': 'text', 'text': t} for t in texts],
            'citations': {'enabled': True},
        }]
        for passage in passages:
            self.entries[passage['key']] = passage
            out.append({
                'type': 'search_result',
                'source': passage['url'] or f"passage:{passage['key']}",
                'title': f"{passage['key']}: {passage['title'] or 'passage'}"[:200],
                'content': [{'type': 'text', 'text': b} for b in passage['blocks']],
                'citations': {'enabled': True},
            })
        return out

    def entry(self, citation) -> Optional[Dict]:
        """The entry a citation points at, by the key its title opens with."""
        found = _KEY_RE.match(str(_get(citation, 'title') or ''))
        return self.entries.get(found.group(1)) if found else None


def _get(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def cited_spans(content) -> List[Tuple[str, List[Any]]]:
    """The text blocks of one response that carry search-result citations,
    in order, each with its citations. A web citation (the web tools' own
    kind) is not one of these: cited_urls reads those."""
    spans = []
    for block in content or []:
        if _get(block, 'type') != 'text':
            continue
        cites = [c for c in (_get(block, 'citations') or []) if _get(c, 'type') == 'search_result_location']
        if cites and (_get(block, 'text') or '').strip():
            spans.append((_get(block, 'text'), cites))
    return spans


def figure_spans(content) -> int:
    """Text blocks of one response that hold a figure of their own and
    carry no citation of any kind: what the Monday quality mail counts as
    uncited. A table or a list a block mixes with prose counts once."""
    count = 0
    for block in content or []:
        if _get(block, 'type') != 'text' or (_get(block, 'citations') or []):
            continue
        text = (_get(block, 'text') or '').split(FOLLOW_UP_MARKER)[0]
        if _distinctive(figures(text)):
            count += 1
    return count


def figures(text: str) -> set:
    """Every number in `text`, written one way: no thousands separators, no
    trailing zeros ("10.0" and "10", "5.00" and "5", "33,333,333" and
    "33333333" are each one figure)."""
    found = set()
    for whole, decimals in _NUMBER_RE.findall(text or ''):
        whole = whole.replace(',', '').lstrip('0') or '0'
        decimals = (decimals or '').rstrip('0')
        found.add(f"{whole}.{decimals}" if decimals else whole)
    return found


def _distinctive(found: set) -> set:
    """The figures that say something when they match: not a year, and not
    a bare count under ten (a "2" is in every document)."""
    out = set()
    for figure in found:
        if '.' in figure:
            out.add(figure)
            continue
        value = int(figure)
        if value >= 10 and not 1900 <= value <= 2100:
            out.add(figure)
    return out


def _clip(text: str, limit: int, tail: bool = False) -> str:
    text = re.sub(r'[ \t]+', ' ', (text or '')).strip()
    if len(text) <= limit:
        return text
    return ('…' + text[-limit:].lstrip()) if tail else (text[:limit].rstrip() + '…')


def open_link(url: str, quote_text: str, page=None) -> Tuple[str, str]:
    """Where "open" goes and what it is called: a PDF at its page when the
    page is known, an HTML page at the passage through a text fragment, the
    document otherwise."""
    if not url:
        return '', ''
    bare = url.split('#')[0].split('?')[0].lower()
    if bare.endswith('.pdf'):
        if page and '#' not in url:
            return f"{url}#page={page}", 'Open at this page'
        return url, 'Open the document'
    if '#' in url or not url.lower().startswith(('http://', 'https://')):
        return url, 'Open the page'
    # The first words of the passage, on one line and free of punctuation a
    # browser would have to match across elements.
    line = next((ln.strip() for ln in (quote_text or '').splitlines() if len(ln.strip()) >= 20), '')
    words = re.findall(r"[A-Za-z0-9$%.,'’-]+", line)[:8]
    if len(words) < 4:
        return url, 'Open the page'
    fragment = quote(' '.join(words).rstrip('.,'), safe='')
    return f"{url}#:~:text={fragment}", 'Open at this passage'


def _passage_ref(entry: Dict, citation, claim_figures: set) -> Dict:
    start = int(_get(citation, 'start_block_index') or 0)
    end = int(_get(citation, 'end_block_index') or start + 1)
    blocks = entry['blocks']
    cited = ''.join(blocks[start:end]) or str(_get(citation, 'cited_text') or '')
    wanted = _distinctive(claim_figures)
    matched = sorted(wanted & figures(cited))
    ref = {
        'title': entry.get('title') or '', 'date': entry.get('date') or '',
        'page': entry.get('page'), 'section': entry.get('section') or '',
        'url': entry.get('url') or '', 'tool': entry.get('tool') or '',
    }
    if wanted and not matched:
        # The claim's figures are not in the paragraphs pointed at.
        url, label = open_link(ref['url'], '', ref['page'])
        ref.update(kind='document', label=LABELS['document'], open_url=url, open_label=label)
        return ref
    url, label = open_link(ref['url'], cited, ref['page'])
    ref.update(
        kind='passage', label=LABELS['passage'], matched=matched,
        quote=_clip(cited, QUOTE_CHARS),
        before=_clip(''.join(blocks[max(0, start - 1):start]), CONTEXT_CHARS, tail=True),
        after=_clip(''.join(blocks[end:end + 1]), CONTEXT_CHARS),
        open_url=url, open_label=label,
    )
    return ref


def _title_from_url(url: str) -> str:
    """A readable name for a source that has only its address: the last
    part of the path, its hyphens as spaces ("kenorland minerals closes
    oversubscribed 16 million financing"), else the host."""
    bare = re.sub(r'^[a-z]+://', '', (url or '').split('#')[0].split('?')[0]).strip('/')
    host, _, path = bare.partition('/')
    last = re.sub(r'\.(pdf|html?|aspx|php)$', '', path.rstrip('/').rsplit('/', 1)[-1], flags=re.I)
    words = re.sub(r'[-_]+', ' ', last).strip()
    # A slug of a few words is a section's name ("news release"), not a title.
    if len(words.split()) >= 4 and re.search(r'[a-z]', words, re.I):
        return words[:1].upper() + words[1:120]
    return host


def _record_ref(entry: Dict, citation) -> Dict:
    start = int(_get(citation, 'start_block_index') or 0)
    end = int(_get(citation, 'end_block_index') or start + 1)
    rows = [entry['rows'][i] for i in range(start, end) if i in entry.get('rows', {})]
    row_url = next((u for u in (_first(r, _ROW_URL_KEYS) for r in rows) if isinstance(u, str) and u), '')
    links = entry.get('links') or []
    tool_link = next((s for s in links if s.get('kind') == 'tool'), None)
    ref = {'tool': entry.get('tool') or '', 'title': '', 'date': '', 'url': '', 'page': None, 'section': ''}
    if row_url:
        row = next(r for r in rows if _first(r, _ROW_URL_KEYS) == row_url)
        match = next((s for s in links if s.get('url') == row_url), None)
        ref.update(kind='record', label=LABELS['record'],
                   title=((match or {}).get('title')
                          or str(_first(row, ('title', 'headline', 'company', 'company_name', 'name')) or '')
                          or _title_from_url(row_url)),
                   date=str((match or {}).get('date') or _first(row, _DATE_KEYS) or ''), url=row_url)
    elif tool_link and not rows:
        # A figure from the scalar fields of a tool that has a page of its
        # own: the tool worked it out.
        ref.update(kind='computed', label=LABELS['computed'], title=tool_link.get('title') or '',
                   section=tool_link.get('subtitle') or '', url=tool_link.get('url') or '')
    else:
        first = next((s for s in links if s.get('kind') != 'tool'), None) or tool_link
        ref.update(kind='record', label=LABELS['record'],
                   title=(first or {}).get('title') or entry.get('checked') or '',
                   date=str((first or {}).get('date') or ''), url=(first or {}).get('url') or '')
    ref['open_url'] = ref['url']
    ref['open_label'] = ('Open the tool' if ref['kind'] == 'computed' else 'Open the source') if ref['url'] else ''
    return ref


def build(answer: str, spans: List[Tuple[str, List[Any]]], book: Optional[ReceiptBook]) -> List[Dict]:
    """The receipts of one answer: each cited span found in the answer's
    text as the reader has it (`answer`: the follow-up line already taken
    off), numbered in order, with a reference per source. Never raises."""
    if not book or not spans or not answer:
        return []
    receipts: List[Dict] = []
    cursor = 0
    try:
        for text, citations in spans:
            needle = (text or '').split(FOLLOW_UP_MARKER)[0].strip()
            if not needle:
                continue
            start = answer.find(needle, cursor)
            if start < 0:
                continue
            cursor = start + len(needle)
            claim_figures = figures(needle)
            refs: List[Dict] = []
            seen = set()
            for citation in citations:
                entry = book.entry(citation)
                if entry is None:
                    continue
                ref = (_passage_ref(entry, citation, claim_figures) if entry['kind'] == 'passage'
                       else _record_ref(entry, citation))
                mark = (ref['kind'], ref.get('url'), ref.get('title'), ref.get('quote', '')[:80])
                if mark in seen:
                    continue
                seen.add(mark)
                refs.append(ref)
            if not refs:
                continue
            # A passage that holds the figure comes before one that does not.
            order = {'passage': 0, 'record': 1, 'computed': 1, 'document': 2}
            refs.sort(key=lambda r: order.get(r['kind'], 3))
            receipts.append({'n': len(receipts) + 1, 'start': start, 'at': cursor, 'refs': refs[:MAX_REFS]})
            if len(receipts) >= MAX_RECEIPTS:
                break
    except Exception:
        import logging
        logging.getLogger(__name__).exception("[RECEIPTS] could not build the receipts")
        return []
    return receipts


def summary(receipts: List[Dict], uncited: int) -> Dict:
    """Counts for the turn's log line and the Monday quality mail."""
    kinds: Dict[str, int] = {}
    for receipt in receipts:
        for ref in receipt.get('refs') or []:
            kinds[ref.get('kind', '?')] = kinds.get(ref.get('kind', '?'), 0) + 1
    return {'receipts': len(receipts), 'uncited': int(uncited or 0), **kinds}
