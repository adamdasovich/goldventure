"""
Section classifier for processed financial documents.

The GPU worker turns a PDF into ordered chunks. For a financial filing the
useful question is not "which chunk mentions cash" but "which chunks ARE the
cash-flow statement", so this module walks a document's chunks in order and
labels contiguous ranges with a statement or MD&A section type. Those ranges
become FinancialDocumentSection rows and a `section_type` key in each chunk's
ChromaDB metadata, which is what lets a query be scoped to the balance sheet
or to the liquidity discussion.

Pure functions, no Django imports: the same code runs in the finalize task,
the backfill command and the unit tests.

Two facts about the input shape matter:

  * Docling exports headings as markdown ('## Consolidated Statements of Cash
    Flows'). The structured chunker on the GPU worker splits at those
    headings and records the heading as the chunk's section_title, so for a
    freshly processed document the heading is usually the first line of the
    chunk. Documents chunked by the old word-window chunker have their
    newlines collapsed, so '##' markers appear inline; both shapes are read.
  * Notes to the financial statements are numbered ('12. Related party
    transactions') and their titles overlap MD&A vocabulary. Once inside
    the notes, only a statement heading or an MD&A title ends the notes
    regime — a note titled 'Exploration and evaluation assets' is a note,
    not the MD&A's exploration section.
"""

import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# Statement headings. Order matters where patterns overlap.
_FS_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ('auditor_report', re.compile(
        r"independent\s+auditors?'?s?\s+report|report\s+of\s+independent\s+registered|"
        r"notice\s+of\s+no\s+auditor\s+review|auditors?'?s?\s+report\s+to|"
        r"management'?s\s+responsibility\s+for\s+financial\s+reporting",
        re.IGNORECASE)),
    ('balance_sheet', re.compile(
        r'statements?\s+of\s+financial\s+position|balance\s+sheets?', re.IGNORECASE)),
    ('cash_flow', re.compile(r'statements?\s+of\s+cash\s+flows?', re.IGNORECASE)),
    ('equity_changes', re.compile(
        r"statements?\s+of\s+changes\s+in\s+(?:shareholders'?|stockholders'?|"
        r"share\s*holders'?)?\s*(?:equity|deficiency|deficit)|"
        r"statements?\s+of\s+(?:shareholders'?|stockholders'?)\s+(?:equity|deficiency)",
        re.IGNORECASE)),
    ('income_statement', re.compile(
        r'statements?\s+of\s+(?:comprehensive\s+)?(?:loss|income|operations|profit|earnings)'
        r'(?:\s+and\s+comprehensive\s+(?:loss|income))?|'
        r'statements?\s+of\s+(?:net\s+)?(?:loss|income)\s+and\s+comprehensive|'
        r'statements?\s+of\s+profit\s+or\s+loss',
        re.IGNORECASE)),
    ('notes', re.compile(
        r'notes\s+to\s+(?:the\s+)?(?:condensed\s+)?(?:interim\s+)?(?:consolidated\s+)?'
        r'(?:interim\s+)?(?:condensed\s+)?financial\s+statements|'
        r'notes\s+to\s+(?:the\s+)?(?:consolidated\s+)?(?:financial\s+)?statements',
        re.IGNORECASE)),
]

_MDA_INTRO = re.compile(
    r"management'?s\s+discussion\s+(?:and|&)\s+analysis|(?<![a-z])md\s*&\s*a(?![a-z])",
    re.IGNORECASE,
)

# MD&A section titles, tested against a heading line. Specific before general.
_MDA_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ('mda_related_party', re.compile(r'related\s+part(?:y|ies)', re.IGNORECASE)),
    ('mda_share_data', re.compile(
        r'outstanding\s+share\s+data|share\s+(?:capital|data)|securities\s+outstanding|'
        r'capital\s+stock|shares?\s+outstanding|disclosure\s+of\s+outstanding|'
        r'outstanding\s+(?:securities|shares|equity)',
        re.IGNORECASE)),
    ('mda_liquidity', re.compile(
        r'liquidity|capital\s+resources|going\s+concern|financial\s+condition|'
        r'working\s+capital|cash\s+(?:position|resources)|capital\s+management|'
        r'financing\s+activities|sources?\s+of\s+(?:funds|financing|capital)',
        re.IGNORECASE)),
    ('mda_results', re.compile(
        r'results\s+of\s+operations|discussion\s+of\s+operations|operating\s+results|'
        r'financial\s+(?:results|performance|review)|summary\s+of\s+quarterly\s+results|'
        r'selected\s+(?:annual|quarterly|financial)\s+(?:information|data|results)|'
        r'review\s+of\s+(?:financial\s+)?results|quarterly\s+results|'
        r'(?:three|six|nine|twelve)\s+months?\s+ended.*compared|'
        r'comparison\s+of|analysis\s+of\s+(?:expenses|operations|results)|'
        r'(?:general\s+and\s+administrative|operating)\s+expenses|net\s+loss',
        re.IGNORECASE)),
    ('mda_risks', re.compile(
        r'risk\s+factors|risks?\s+and\s+uncertaint|risk\s+management|'
        r'financial\s+instruments?(?:\s+and\s+(?:other\s+)?(?:risk|instruments))?|'
        r'risks?\s+(?:related|relating)\s+to',
        re.IGNORECASE)),
    ('mda_outlook', re.compile(
        r'outlook|subsequent\s+events?|(?<![a-z])plans?(?:\s+for|\s+and)?(?![a-z])|'
        r'proposed\s+transactions?|future\s+(?:plans|outlook|developments)|'
        r'events\s+after\s+the\s+reporting',
        re.IGNORECASE)),
    ('mda_highlights', re.compile(
        r'highlights|significant\s+events|recent\s+developments|key\s+events|'
        r'corporate\s+(?:update|developments|activities|highlights)|'
        r'summary\s+of\s+(?:the\s+)?(?:quarter|period|activities)|'
        r'(?:quarter|period|year)\s+in\s+review|overall\s+performance',
        re.IGNORECASE)),
    ('mda_exploration', re.compile(
        r'exploration|mineral\s+propert|project(?:s)?(?:\s+(?:update|overview|review|summary))?(?![a-z])|'
        r'propert(?:y|ies)(?:\s+(?:update|overview|summary))?(?![a-z])|'
        r'operations?\s+(?:update|review|overview)|drilling|'
        r'technical\s+(?:information|disclosure|update)|mineral\s+resource',
        re.IGNORECASE)),
    ('mda_overview', re.compile(
        r'overview|introduction|description\s+of\s+(?:the\s+)?business|'
        r'nature\s+of\s+(?:the\s+)?business|business\s+(?:overview|description)|'
        r'about\s+the\s+company|company\s+(?:profile|background)|(?<![a-z])general(?![a-z])|'
        r'corporate\s+(?:overview|profile|structure)|basis\s+of\s+(?:presentation|preparation)|'
        r'date\s+of\s+report|scope\s+of\s+(?:the\s+)?(?:analysis|report)',
        re.IGNORECASE)),
    ('mda_other', re.compile(
        r'off-?balance|critical\s+accounting|accounting\s+(?:policies|estimates|standards|'
        r'pronouncements)|changes\s+in\s+accounting|forward[-\s]looking|cautionary|'
        r'internal\s+controls?|disclosure\s+controls|qualified\s+person|'
        r'additional\s+information|approval|other\s+information|commitments|contingenc|'
        r'transactions\s+between|use\s+of\s+estimates|contractual\s+obligations|'
        r'legal\s+(?:proceedings|matters)|dividends?|segment(?:ed)?\s+information|'
        r'income\s+tax|environmental|management\s+and\s+directors|directors\s+and\s+officers|'
        r'corporate\s+governance|other\s+(?:matters|items)|non-?(?:gaap|ifrs)',
        re.IGNORECASE)),
]

_FRONT_MATTER = re.compile(r'table\s+of\s+contents|^\s*contents\s*$|^\s*index\s*$', re.IGNORECASE)
# Where a heading's title ends and its period qualifier begins.
_QUALIFIER_SPLIT = re.compile(
    r'\s+[-–—:]\s+|\s*\(|\s+(?:as\s+at|as\s+of|for\s+the|ended|ending|at)\s+(?=\w)',
    re.IGNORECASE,
)

# A numbered note title: '12. Related party transactions', '3 - Exploration'.
_NOTE_HEADING = re.compile(
    r'^\s*(?:#{1,6}\s*)?(?:(\d{1,2})\s*[.:\-–)]\s*|(\d{1,2}\.\d{1,2})\s+)([A-Za-z][^\n]{2,120})$'
)
# Line items and prose that name a statement, sorted by which statement they
# belong to. Docling drops a statement title that was set as an image (1911
# Gold's cash-flow and balance-sheet pages arrive as '## 1911 Gold Corporation'
# plus '<!-- image -->' and then the table), so the table's own rows are the
# fallback evidence. Two distinct hits are required.
_STATEMENT_ROW_MARKERS: List[Tuple[str, re.Pattern]] = [
    ('cash_flow', re.compile(
        r'operating\s+activities|investing\s+activities|financing\s+activities|'
        r'cash\s+flows?\s+(?:from|used|provided)|net\s+(?:increase|decrease|change)\s+in\s+cash|'
        r'cash,?\s+(?:beginning|end)\s+of\s+(?:the\s+)?(?:period|year)',
        re.IGNORECASE)),
    ('balance_sheet', re.compile(
        r'total\s+assets|total\s+liabilities|total\s+(?:current\s+)?(?:assets|liabilities)|'
        r'current\s+assets|current\s+liabilities|non-?current\s+(?:assets|liabilities)|'
        r"total\s+(?:shareholders'?|stockholders'?)?\s*(?:equity|deficiency)|"
        r'total\s+liabilities\s+and',
        re.IGNORECASE)),
    ('income_statement', re.compile(
        r'net\s+(?:loss|income)(?:\s+and\s+comprehensive)?|(?:loss|income)\s+per\s+share|'
        r'comprehensive\s+(?:loss|income)|total\s+(?:expenses|operating\s+expenses)|'
        r'(?:loss|income)\s+before|weighted\s+average\s+number',
        re.IGNORECASE)),
    ('equity_changes', re.compile(
        r'number\s+of\s+(?:common\s+)?shares|balance,?\s+(?:beginning|as\s+at|at)|'
        r'share-?based\s+payment\s+(?:and\s+warrant\s+)?reserve|'
        r'(?:shares?\s+issued|issued\s+for|exercise\s+of)\s+',
        re.IGNORECASE)),
]
_STATEMENT_TYPES = frozenset(t for t, _ in _STATEMENT_ROW_MARKERS)


def statement_from_table(text: str) -> Optional[str]:
    """
    Which statement a chunk's table rows belong to, or None.

    Only table rows are read (lines starting with '|'), at least three of
    them, and the winning statement needs two distinct marker hits with a
    clear lead — the equity statement shares 'net loss' with the income
    statement, and the notes are never consulted (the caller keeps this out
    of the notes regime).
    """
    rows = [l for l in (text or '').split('\n') if l.lstrip().startswith('|')]
    if len(rows) < 3:
        return None
    joined = '\n'.join(rows).lower()
    scores = []
    for section_type, pattern in _STATEMENT_ROW_MARKERS:
        hits = {m.group(0).lower() for m in pattern.finditer(joined)}
        scores.append((len(hits), section_type))
    scores.sort(reverse=True)
    best, runner = scores[0], scores[1]
    if best[0] >= 2 and best[0] > runner[0]:
        return best[1]
    return None
# Markdown heading line, or an inline '## heading' marker left by the old
# newline-collapsing chunker.
_MD_HEADING_LINE = re.compile(r'^\s*#{1,6}\s+(.+?)\s*$')
_INLINE_HEADING = re.compile(r'(?:^|\s)#{1,6}\s+([^#\n]{3,160}?)(?=\s+#{1,6}\s|\s*$|\n)')

MAX_HEADING_LEN = 160


def _candidate_lines(text: str) -> List[Tuple[int, str]]:
    """(offset, heading_text) for every line that could be a heading."""
    out: List[Tuple[int, str]] = []
    if not text:
        return out
    if '\n' in text:
        pos = 0
        for line in text.split('\n'):
            stripped = line.strip()
            if stripped and len(stripped) <= MAX_HEADING_LEN and _heading_shaped(stripped):
                # Keep the '#' marker: classify_heading treats a markdown
                # heading more generously than a bare line.
                out.append((pos, stripped))
            pos += len(line) + 1
    else:
        for m in _INLINE_HEADING.finditer(text):
            line = m.group(1).split('|', 1)[0].strip()
            if _heading_shaped(line):
                out.append((m.start(), '## ' + line))
    return out


def _heading_shaped(line: str) -> bool:
    """Not a table row, not a line of figures."""
    if line.startswith('|') or line.startswith('---'):
        return False
    digits = sum(ch.isdigit() for ch in line)
    return digits <= max(4, len(line) * 0.15)


FS_TYPES = frozenset(t for t, _ in _FS_PATTERNS)


def classify_heading(heading: str, in_statements: bool = False) -> Optional[Tuple[str, str]]:
    """
    (section_type, cleaned_heading) for a heading line, or None.

    Financial-statement headings win over MD&A vocabulary. Inside the
    statements regime (the current section is a statement or the notes),
    only another statement heading, an MD&A title or a numbered note title
    changes section: a balance-sheet line item 'Cash' or a note titled
    'Exploration and evaluation assets' must not read as MD&A.
    """
    if not heading:
        return None
    h = re.sub(r'\s+', ' ', heading).strip(' \t:|-–—#*')
    if not h or len(h) > MAX_HEADING_LEN:
        return None
    low = h.lower()

    is_md_heading = heading.lstrip().startswith('#')
    for section_type, pattern in _FS_PATTERNS:
        m = pattern.search(low)
        if not m:
            continue
        # A statement title is a heading or opens the line; prose that
        # mentions a statement ('...were recognized on the Statement of
        # Financial Position.') ends with a period and names it late.
        if h.endswith('.') and not is_md_heading:
            continue
        if m.start() > 70 and not is_md_heading:
            continue
        return section_type, h
    if _MDA_INTRO.search(low):
        return 'mda_overview', h
    if in_statements:
        if _NOTE_HEADING.match(h):
            return 'notes', h
        return None
    if _FRONT_MATTER.search(low):
        return 'front_matter', h
    # An MD&A title is short and title-like; a sentence that happens to contain
    # 'liquidity' is prose. Cap the words a heading may have, refuse a line
    # ending in a period, and refuse digits beyond a leading section number.
    if len(h.split()) > 12:
        return None
    if h.endswith('.') and not re.match(r'^\d{1,2}\.', h):
        return None
    body = re.sub(r'^\s*\d{1,2}(?:\.\d{1,2})?\s*[.:\-–)]?\s*', '', h)
    # MD&A headings routinely carry a period qualifier — 'Results of
    # Operations – Three Months Ended June 30, 2026', 'Outstanding Share Data
    # as at August 28, 2026', 'Selected Quarterly Information (Q2 2026)'.
    # Judge the title before the qualifier; digits there ('Cash of $1,234,567
    # at June 30') mean a line item, not a heading.
    title = _QUALIFIER_SPLIT.split(body, 1)[0].strip()
    if not title or any(ch.isdigit() for ch in title):
        return None
    for section_type, pattern in _MDA_PATTERNS:
        if pattern.search(title.lower()):
            return section_type, h
    return None


def classify_chunks(chunks: Sequence[Tuple[int, str, str]],
                    doc_kind: str = '') -> List[Dict]:
    """
    Label a document's chunks with section ranges.

    `chunks` is an ordered sequence of (chunk_index, section_title, text).
    Returns a list of {'section_type', 'heading', 'first_chunk_index',
    'last_chunk_index'} covering every chunk in order. Chunks before the
    first recognised heading are 'front_matter'; chunks with no heading
    inherit the section in force.
    """
    ranges: List[Dict] = []
    current_type: Optional[str] = None
    current_heading = ''
    in_statements = False
    is_mda_doc = doc_kind.endswith('_mda')

    def _open(section_type: str, heading: str, index: int):
        nonlocal current_type, current_heading
        if ranges and ranges[-1]['section_type'] == section_type \
                and ranges[-1]['heading'] == heading:
            ranges[-1]['last_chunk_index'] = index
        else:
            ranges.append({
                'section_type': section_type,
                'heading': heading[:300],
                'first_chunk_index': index,
                'last_chunk_index': index,
            })
        current_type, current_heading = section_type, heading

    for index, section_title, text in chunks:
        text = text or ''
        # Headings that start a section within this chunk, in text order.
        found: List[Tuple[int, str, str]] = []
        for offset, line in _candidate_lines(text):
            verdict = classify_heading(line, in_statements=in_statements)
            if verdict:
                found.append((offset, verdict[0], verdict[1]))
                in_statements = verdict[0] in FS_TYPES

        # section_title comes from the chunker's '##' line, so judge it as a
        # markdown heading: a long company-name prefix must not read as prose.
        title_verdict = (classify_heading('## ' + section_title, in_statements=in_statements)
                         if section_title else None)

        # A '(continued)' heading is the chunker repeating the heading it
        # split under, not a section starting here; whatever the previous
        # chunk turned out to be governs this one too.
        first_is_continued = bool(found and found[0][2].lower().rstrip().endswith('(continued)'))
        if first_is_continued and current_type:
            found[0] = (found[0][0], current_type, current_heading)

        # What section does THIS chunk belong to?
        early_cut = max(80, int(len(text) * 0.3))
        chunk_type, chunk_heading = current_type, current_heading
        if found and found[0][0] <= early_cut:
            chunk_type, chunk_heading = found[0][1], found[0][2]
        elif title_verdict and (current_type is None or title_verdict[1] != current_heading):
            chunk_type, chunk_heading = title_verdict
        elif found and current_type is None:
            chunk_type, chunk_heading = found[0][1], found[0][2]

        if chunk_type is None:
            chunk_type, chunk_heading = 'front_matter', (section_title or '')[:300]
            # An MD&A that opens without a recognised heading is still MD&A.
            if is_mda_doc and index > 0:
                chunk_type = 'mda_overview'

        # A statement whose title Docling lost (set as an image) arrives
        # with a company-name heading or none and inherits its neighbour.
        # Before the notes begin, let the table's own rows say which
        # statement it is. Only when no recognised heading opens this chunk.
        # Also when the chunk opens with the auditor's notice or nothing:
        # a balance sheet whose title was an image lands in the notice's
        # chunk, table and all.
        opens_with_notice = bool(found and found[0][0] <= early_cut
                                 and found[0][1] in ('auditor_report', 'front_matter'))
        opens_with_heading = bool(found and found[0][0] <= early_cut
                                  and not opens_with_notice and not first_is_continued)
        in_mda = (chunk_type or '').startswith('mda_') or (current_type or '').startswith('mda_')
        if (not is_mda_doc and not in_mda and not opens_with_heading
                and chunk_type != 'notes' and current_type != 'notes'):
            by_table = statement_from_table(text)
            if by_table and by_table != chunk_type:
                chunk_type = by_table
                chunk_heading = (section_title or f'{by_table} (from table rows)')[:300]
                current_type, current_heading = chunk_type, chunk_heading
                # The table's verdict also governs what follows; the notice
                # heading this chunk opened with must not take that back. A
                # genuine statement heading later in the chunk still counts.
                found = found[1:] if opens_with_notice else found
                title_verdict = None
        _open(chunk_type, chunk_heading, index)

        # A heading later in the chunk governs what follows.
        if found:
            current_type, current_heading = found[-1][1], found[-1][2]
        elif title_verdict and chunk_type == title_verdict[0]:
            current_type, current_heading = title_verdict
        in_statements = current_type in FS_TYPES

    return ranges


def section_map(ranges: Iterable[Dict]) -> Dict[int, str]:
    """chunk_index -> section_type, from classify_chunks() output."""
    out: Dict[int, str] = {}
    for r in ranges:
        for i in range(r['first_chunk_index'], r['last_chunk_index'] + 1):
            out[i] = r['section_type']
    return out


# --------------------------------------------------------------------------
# Content audit
# --------------------------------------------------------------------------

_STATEMENT_ANY = re.compile(
    r'statements?\s+of\s+financial\s+position|balance\s+sheets?|'
    r'statements?\s+of\s+cash\s+flows?|statements?\s+of\s+(?:comprehensive\s+)?'
    r'(?:loss|income|operations)',
    re.IGNORECASE,
)
_IMAGE_MARKER = re.compile(r'<!--\s*image\s*-->', re.IGNORECASE)


def document_looks_financial(doc_kind: str, texts: Sequence[str],
                             ranges: Sequence[Dict]) -> Tuple[bool, str]:
    """
    Post-processing audit: does the extracted text read as the filing the
    link said it was? Mirrors the technical pipeline's morning audit, which
    reverts announcement PDFs that slipped through the URL gates.
    """
    joined = ' '.join(texts[:12])
    meaningful = len(_IMAGE_MARKER.sub('', joined).strip())
    if meaningful < 400:
        return False, f'contains no searchable text ({meaningful} chars beyond image markers)'
    types = {r['section_type'] for r in ranges}
    if doc_kind in ('annual_fs', 'interim_fs'):
        if types & {'balance_sheet', 'income_statement', 'cash_flow'} or _STATEMENT_ANY.search(joined):
            return True, 'statement headings present'
        return False, 'no balance sheet, income statement or cash-flow statement found'
    if doc_kind in ('annual_mda', 'interim_mda'):
        mda_types = {t for t in types if t.startswith('mda_')}
        if _MDA_INTRO.search(joined) or len(mda_types) >= 2:
            return True, 'MD&A headings present'
        return False, "no MD&A title and fewer than two MD&A sections found"
    if doc_kind == 'annual_report':
        if _STATEMENT_ANY.search(' '.join(texts)) or _MDA_INTRO.search(' '.join(texts)) \
                or {t for t in types if t.startswith('mda_')}:
            return True, 'financial content present'
        return False, 'no statements or MD&A content found'
    return True, 'not audited for this kind'
