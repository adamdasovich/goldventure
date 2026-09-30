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
        r"independent\s+auditors?['’]?s?\s+report|report\s+of\s+independent\s+registered|"
        r"notice\s+of\s+no\s+auditor\s+review|auditors?['’]?s?\s+report\s+to|"
        r"management['’]?s\s+responsibility\s+for\s+financial\s+reporting",
        re.IGNORECASE)),
    # The CAS 700/570/701/720 sub-headings belong to the auditor's report.
    # Docling often sets the report's own title as a page header that lands
    # after them (Tier One 5896: Opinion, Basis for Opinion, Material
    # Uncertainty, Key Audit Matters, then 'INDEPENDENT AUDITOR'S REPORT'),
    # so on their own they fell to MD&A vocabulary — 'Material Uncertainty
    # Related to Going Concern' became mda_liquidity in all 26 filings that
    # carry it, and the weekly report, which reads the going-concern
    # paragraph from auditor_report ranges, published no material
    # uncertainty for 10 of 678 filings that have one. Not inside an MD&A
    # (classify_heading's in_mda), where a going-concern heading is the
    # MD&A's own liquidity discussion.
    ('auditor_report', re.compile(
        r"^(?:our\s+|qualified\s+|adverse\s+|unqualified\s+)?opinions?$|^disclaimer\s+of\s+opinion$|"
        r"basis\s+for\s+(?:qualified\s+|adverse\s+)?opinion|basis\s+for\s+disclaimer|"
        r"material\s+uncertaint(?:y|ies)\s+(?:related|relating)\s+to\s+(?:the\s+)?going\s+concern|"
        r"key\s+audit\s+matters?|emphasis\s+of\s+matters?|what\s+we\s+have\s+audited|"
        r"information\s+other\s+than\s+the\s+(?:consolidated\s+)?financial\s+statements|"
        r"responsibilities\s+of\s+management\s+and\s+those\s+charged\s+with\s+governance|"
        r"auditors?['’]?s?\s+responsibilit(?:y|ies)\s+for\s+the\s+audit|"
        r"report\s+on\s+the\s+audit\s+of\s+the\s+(?:consolidated\s+)?financial",
        re.IGNORECASE)),
    # 'Off-Balance Sheet Arrangements' is an MD&A section (NI 51-102F1 1.8).
    # Matched as a balance sheet it put 234 MD&A ranges into the statements
    # regime and let misfiled MD&As (Freegold 1272, Nuvau 1407) pass the
    # statements audit. The dash class takes the typeset hyphens and dashes
    # (U+2010-U+2014) too: 'Off–Balance Sheet' with an en dash still read
    # as a balance sheet when only the ASCII hyphen was excluded.
    ('balance_sheet', re.compile(
        r'statements?\s+of\s+financial\s+position|(?<!off[-‐-—\s])balance\s+sheets?',
        re.IGNORECASE)),
    ('cash_flow', re.compile(r'statements?\s+of\s+cash\s+flows?', re.IGNORECASE)),
    ('equity_changes', re.compile(
        r"statements?\s+of\s+changes?\s+in\s+(?:shareholders'?|stockholders'?|"
        r"share\s*holders'?)?\s*(?:equity|deficiency|deficit)|"
        r"statements?\s+of\s+(?:shareholders'?|stockholders'?)\s+(?:equity|deficiency)",
        re.IGNORECASE)),
    # '(Loss)' in brackets, for a period that could go either way: Silvercorp's
    # 'Statements of (Loss) Income' (5511), Scottie's '(Loss) Gain' (1507),
    # Luca's '(loss) earnings and comprehensive (loss) earnings' (4211).
    ('income_statement', re.compile(
        r'statements?\s+of\s+(?:comprehensive\s+)?\(?(?:loss|income|operations|profit|earnings)'
        r'(?:\s+and\s+comprehensive\s+(?:loss|income))?|'
        r'statements?\s+of\s+(?:net\s+)?\(?(?:loss|income)\)?\s+and\s+comprehensive|'
        r'statements?\s+of\s+profit\s+or\s+loss',
        re.IGNORECASE)),
    ('notes', re.compile(
        r'notes\s+to\s+(?:the\s+)?(?:condensed\s+)?(?:interim\s+)?(?:consolidated\s+)?'
        r'(?:interim\s+)?(?:condensed\s+)?financial\s+statements|'
        r'notes\s+to\s+(?:the\s+)?(?:consolidated\s+)?(?:financial\s+)?statements',
        re.IGNORECASE)),
]
_CAS_SUBHEADINGS = _FS_PATTERNS[1][1]

# French statement titles. Wallbridge files its statements in both
# languages and the English-only patterns found no statement in the French
# ones, so the finalize audit rejected three real filings (6181, 6185,
# 6189). Up to four adjectives sit between the noun and its subject:
# 'États consolidés intermédiaires résumés de la situation financière'.
# Held to a title's shape (see _title_prefix_ok): French prose names the
# statements too — 'une comparaison des principaux éléments de l'état de la
# situation financière' in Wallbridge's own MD&A.
_FR_GAP = r"\s+(?:[\w'’]+\s+){0,4}?"
_FS_PATTERNS_FR: List[Tuple[str, re.Pattern]] = [
    ('auditor_report', re.compile(
        r"rapport\s+de(?:s|\s+l['’])\s*auditeurs?\s+ind[ée]pendants?", re.IGNORECASE)),
    ('balance_sheet', re.compile(
        r'[ée]tats?' + _FR_GAP + r'de\s+la\s+situation\s+financi[èe]re|(?<![a-z])bilans?(?![a-z])',
        re.IGNORECASE)),
    ('cash_flow', re.compile(
        r'(?:[ée]tats?|tableaux?)' + _FR_GAP + r'des\s+flux\s+de\s+tr[ée]sorerie', re.IGNORECASE)),
    ('equity_changes', re.compile(
        r"[ée]tats?" + _FR_GAP + r"(?:des\s+variations|de\s+l['’][ée]volution)\s+des\s+capitaux\s+propres",
        re.IGNORECASE)),
    ('income_statement', re.compile(
        r'[ée]tats?' + _FR_GAP + r'(?:du\s+r[ée]sultat|des\s+r[ée]sultats|de\s+la\s+perte|des\s+pertes)',
        re.IGNORECASE)),
    ('notes', re.compile(
        r'notes\s+(?:compl[ée]mentaires\s+|annexes\s+|aff[ée]rentes\s+)?aux\s+[ée]tats\s+financiers',
        re.IGNORECASE)),
]

# 'rapport de gestion' is the French MD&A (Wallbridge files both languages).
# The possessive is optional: Cassiar and Surge title theirs 'Management
# Discussion and Analysis'. Docling escapes the ampersand ('MD&amp;A',
# Talisker 5890).
_MDA_INTRO = re.compile(
    r"management(?:['’]?s)?\s+discussion\s+(?:and|&(?:amp;)?)\s+analysis|"
    r"(?<![a-z])md\s*&(?:amp;)?\s*a(?![a-z])|"
    r"rapport\s+de\s+gestion",
    re.IGNORECASE,
)

# MD&A section titles, tested against a heading line. Specific before general.
_MDA_PATTERNS: List[Tuple[str, re.Pattern]] = [
    # A title that ends in 'risk(s)' is a risk section whatever it opens
    # with: 'Exploration and Mining Risks' (Nuvau 1407) read as exploration,
    # 'Liquidity Risk' as liquidity — 142-163 ranges a mda_risks search missed.
    ('mda_risks', re.compile(r'(?<![a-z])risks?$', re.IGNORECASE)),
    ('mda_related_party', re.compile(r'related\s+part(?:y|ies)', re.IGNORECASE)),
    ('mda_share_data', re.compile(
        r'outstanding\s+share\s+data|share\s+(?:capital|data)|securities\s+outstanding|'
        r'capital\s+stock|shares?\s+outstanding|disclosure\s+of\s+outstanding|'
        r'outstanding\s+(?:securities|shares|equity)|'
        # Share-based plans are share data, not outlook: a bare 'plans?' in
        # mda_outlook filed 'Stock Option Plan' and 'Shareholder Rights Plan'
        # there (15 ranges).
        r'(?:stock|share)\s+options?(?:\s+plans?)?|(?:restricted|performance|deferred)\s+share\s+units?|'
        r'(?:equity|share|long[-\s]term|omnibus)\s+(?:equity\s+)?(?:based\s+)?(?:incentive|compensation)\s+plans?|'
        r'omnibus\s+(?:equity\s+)?plans?|(?:shareholders?[\'’]?|share)\s+rights\s+plans?|'
        r'incentive\s+(?:stock\s+|share\s+)?(?:option\s+)?plans?',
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
    # 'plan' only in its outlook senses: a bare 'plans?' matched 42 headings
    # such as 'Plan View' and 'Plan of Arrangement'.
    ('mda_outlook', re.compile(
        r'outlook|subsequent\s+events?|(?<![a-z])plans?\s+(?:for|and\s+(?:outlook|objectives|milestones))|'
        r'(?:future|business|work|operating|development)\s+plans?|plan\s+of\s+operations?|'
        r'^(?:our\s+)?plans$|proposed\s+transactions?|future\s+(?:outlook|developments)|'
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
        r'off[-‐-—\s]?balance|critical\s+accounting|accounting\s+(?:policies|estimates|standards|'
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
# 'CONTENTS' anywhere in a chunk's opening: Equinox's runs on from the title.
# A contents page: a line, or the end of a heading line, that reads
# 'CONTENTS' (Equinox's runs on from the title). Not the word inside prose:
# 'the contents of the escrow account' opens a real balance sheet.
_CONTENTS_PAGE = re.compile(r'(?:^|\n)[^\n|]*(?<![a-z])(?:table\s+of\s+)?contents\s*(?:\n|$)', re.IGNORECASE)
# Where a heading's title ends and its period qualifier begins.
_QUALIFIER_SPLIT = re.compile(
    r'\s+[-–—:]\s+|\s*\(|\s+(?:as\s+at|as\s+of|for\s+the|ended|ending|at)\s+(?=\w)',
    re.IGNORECASE,
)

# A numbered note title: '12. Related party transactions', '3 - Exploration'.
# 'Note 11: (Income) loss per share' too (Fury 3406): unnumbered by the
# digit-first form, its per-share table read as the income statement.
_NOTE_HEADING = re.compile(
    r'^\s*(?:#{1,6}\s*)?(?:notes?\s+)?(?:(\d{1,2})\s*[.:\-–)]\s*|(\d{1,2}\.\d{1,2})\s+)([A-Za-z(][^\n]{2,120})$',
    re.IGNORECASE,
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
        r'total\s+liabilities\s+and|'
        # The block captions alone, as a whole cell: North Arrow 4674 prints
        # 'ASSETS' / 'LIABILITIES' and no 'total' or 'current assets' row.
        r"(?<=\|)\s*(?:assets|liabilities)\s*:?\s*(?=\|)|"
        r"liabilities\s+and\s+(?:shareholders['’]?\s+|stockholders['’]?\s+)?(?:equity|deficiency|deficit)",
        re.IGNORECASE)),
    # '(Loss)' in brackets too: Emerita's untitled income statement (2912)
    # reads '(Loss) and comprehensive (loss) for the period', '(Loss) per
    # share', and scored one marker.
    ('income_statement', re.compile(
        r'net\s+\(?(?:loss|income)\)?(?:\s+and\s+comprehensive)?|\(?(?:loss|income)\)?\s+per\s+share|'
        r'comprehensive\s+\(?(?:loss|income)\)?|total\s+(?:expenses|operating\s+expenses)|'
        r'\(?(?:loss|income)\)?(?:\s+for\s+the\s+(?:period|year))?\s+before|weighted\s+average\s+number',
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
    # A contents page lists the statements by name, and its rows score as
    # whichever it names most (Equinox 3128).
    if _CONTENTS_PAGE.search('\n'.join((text or '').split('\n')[:3])):
        return None
    scores = _table_scores(text)
    if not scores:
        return None
    ranked = sorted(((n, t) for t, n in scores.items()), reverse=True)
    best, runner = ranked[0], ranked[1]
    if best[0] >= 2 and best[0] > runner[0]:
        return best[1]
    return None


def _table_scores(text: str) -> Dict[str, int]:
    """Distinct marker hits per statement over a chunk's table rows; {} under three rows."""
    rows = [l for l in (text or '').split('\n') if l.lstrip().startswith('|')]
    if len(rows) < 3:
        return {}
    joined = '\n'.join(rows).lower()
    # One marker per phrase, whatever its spelling: an equity statement's
    # 'Accumulated other comprehensive income (loss)' column read as three
    # income markers ('comprehensive income', 'comprehensive loss',
    # 'comprehensive (loss)') and tied its own rows (Tier One 5904).
    return {
        section_type: len({re.sub(r'\b(?:loss|income)\b', 'result',
                                  re.sub(r'[\s:()]+', ' ', m.group(0))).strip()
                           for m in pattern.finditer(joined)})
        for section_type, pattern in _STATEMENT_ROW_MARKERS
    }


def table_overrules_heading(text: str, heading_type: str) -> Optional[str]:
    """
    The statement a chunk's rows unambiguously are when a statement heading
    opens the chunk and names another one, or None.

    Docling sometimes hangs the next page's title over a table whose own
    title was an image: Tier One 5896 chunk 15 opens 'Consolidated
    Statements of Loss' over a balance sheet (7 balance-sheet markers, 1
    income), so the filing had no balance-sheet range and the weekly report
    printed dashes for its cash. Three distinct hits against at most one for
    the heading's own statement is the bar; anything closer keeps the heading.
    """
    scores = _table_scores(text)
    winner = statement_from_table(text) if scores else None
    if (winner and winner != heading_type and scores[winner] >= 3
            and scores.get(heading_type, 0) <= 1):
        return winner
    return None
# Markdown heading line, or an inline '## heading' marker left by the old
# newline-collapsing chunker.
_MD_HEADING_LINE = re.compile(r'^\s*#{1,6}\s+(.+?)\s*$')
_INLINE_HEADING = re.compile(r'(?:^|\s)#{1,6}\s+([^#\n]{3,160}?)(?=\s+#{1,6}\s|\s*$|\n)')

MAX_HEADING_LEN = 160


def _drop_trailing_qualifier(heading: str) -> str:
    """
    A heading over MAX_HEADING_LEN with its trailing bracketed qualifiers
    removed, one at a time, until it fits: Luca's 'statements of (loss)
    earnings and comprehensive (loss) earnings (Unaudited - Expressed in
    thousands of US dollars, except share and per share amounts)' (4211)
    was too long to be a heading at all, so the filing had no income
    statement. Returned unchanged when it fits or has no such qualifier.
    """
    h = heading
    while len(h) > MAX_HEADING_LEN and h.rstrip().endswith(')') and ' (' in h:
        h = h.rstrip().rpartition(' (')[0]
    return h


def _candidate_lines(text: str) -> List[Tuple[int, str]]:
    """(offset, heading_text) for every line that could be a heading."""
    out: List[Tuple[int, str]] = []
    if not text:
        return out
    if '\n' in text:
        pos = 0
        for line in text.split('\n'):
            # Any line, not only a '##' one: Pacifica's statement titles sit
            # on the line under a company-name heading, '(An Exploration
            # Stage Company) Condensed Interim Statements of Cash Flows Nine
            # Months Ended December 31, 2024 and 2023 (Expressed in Canadian
            # Dollars, Unaudited)', 161 characters (869, 871).
            stripped = _drop_trailing_qualifier(line.strip())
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

_STATEMENT_FOOTER = re.compile(
    r'^(?:see\s+(?:the\s+)?(?:accompanying\s+)?|the\s+accompanying\s+)notes', re.IGNORECASE)
# Markdown and typographic bullets, and U+F0B7 — the Symbol-font bullet
# Docling passes through from Word-made PDFs ('-  the consolidated ...').
_LIST_ITEM = re.compile(r'^(?:[-*•·▪]\s|)')
_TITLE_CONNECTORS = frozenset({'the', 'and', 'of', 'for', 'a', 'an', 'to', 'on', 'its',
                               'de', 'du', 'des', 'la', 'le', 'les', 'et'})


def _title_prefix_ok(h: str, start: int) -> bool:
    """
    Before a title a heading carries only a company name or a form number,
    in title or upper case; a lower-case word ('comprises', 'included in',
    'une comparaison') means a sentence that names the title.
    """
    return not any(w[0].islower() and w.lower() not in _TITLE_CONNECTORS
                   for w in re.findall(r"[^\W\d_][\w'’]*", h[:start]))


def is_mda_title(heading: str) -> bool:
    """
    True for a line that is the MD&A's own title ('Management's Discussion
    and Analysis', a running page header naming it), not prose that names
    it. The auditor's CAS 720 paragraph — 'Management is responsible for
    the other information. The other information comprises Management's
    Discussion and Analysis' — was read as the title and made 44 ranges of
    pure statements (Aston Bay 1, Eminent 3019) look like combined filings.
    Same shape rules as a statement title: early in the line, and no
    closing period unless it is a markdown heading.
    """
    if not heading:
        return False
    is_md_heading = heading.lstrip().startswith('#')
    h = re.sub(r'\s+', ' ', heading).strip(' \t:|-–—#*')
    if not h or len(h) > MAX_HEADING_LEN or _LIST_ITEM.match(heading.lstrip()):
        return False
    m = _MDA_INTRO.search(h.lower())
    if not m or not _title_prefix_ok(h, m.start()):
        return False
    if is_md_heading:
        return True
    return m.start() <= 70 and not h.endswith('.')


def classify_heading(heading: str, in_statements: bool = False,
                     in_mda: bool = False, in_notes: bool = False) -> Optional[Tuple[str, str]]:
    """
    (section_type, cleaned_heading) for a heading line, or None.

    Financial-statement headings win over MD&A vocabulary. Inside the
    statements regime (the current section is a statement or the notes),
    only another statement heading, an MD&A title or a numbered note title
    changes section: a balance-sheet line item 'Cash' or a note titled
    'Exploration and evaluation assets' must not read as MD&A. Inside an
    MD&A (in_mda) or the notes (in_notes) the auditor's CAS sub-headings
    are not looked for: a note's own 'Material uncertainty related to going
    concern' or a bare 'Opinion' line would reopen the auditor's report
    after the statements. The report's own title still opens it there.
    """
    if not heading:
        return None
    h = re.sub(r'\s+', ' ', _drop_trailing_qualifier(heading)).strip(' \t:|-–—#*')
    if not h or len(h) > MAX_HEADING_LEN:
        return None
    low = h.lower()

    is_md_heading = heading.lstrip().startswith('#')
    # The footer under every statement page ('See accompanying notes to the
    # financial statements') names the notes but opens nothing; read as a
    # notes heading it switched off the table-row fallback for the next page.
    if _STATEMENT_FOOTER.match(low):
        return None
    # A list item is not a title. The auditor's 'What we have audited' lists
    # every statement ('- the consolidated statements of cash flows for each
    # of the years ended ...'), which flipped Axo 2319's report into the
    # statements and hid its going-concern paragraph there.
    is_list_item = bool(_LIST_ITEM.match(heading.lstrip()))
    for section_type, pattern in _FS_PATTERNS:
        if (in_mda or in_notes) and pattern is _CAS_SUBHEADINGS:
            continue
        m = pattern.search(low)
        if not m or is_list_item:
            continue
        # A statement title is a heading or opens the line; prose that
        # mentions a statement ('...were recognized on the Statement of
        # Financial Position.') ends with a period and names it late.
        if h.endswith('.') and not is_md_heading:
            continue
        if m.start() > 70 and not is_md_heading:
            continue
        return section_type, h
    for section_type, pattern in _FS_PATTERNS_FR:
        m = pattern.search(low)
        if (m and not is_list_item and _title_prefix_ok(h, m.start())
                and (is_md_heading or (not h.endswith('.') and m.start() <= 70))):
            return section_type, h
    if is_mda_title(heading):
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


_GOING_CONCERN_HEADING = re.compile(
    r'material\s+uncertaint(?:y|ies)\s+(?:related|relating)\s+to\s+(?:the\s+)?going\s+concern',
    re.IGNORECASE)


def _same_section(verdict_type: str, line: str, live_type: Optional[str],
                  overview_open: bool = True) -> bool:
    """
    True when a recognised heading continues the section in force rather
    than opening one.

    * Inside the MD&A, its title again is the running page header: 909
      ranges in 141 filings were reopened as mda_overview that way (Quartz
      Mountain 1423's results pages among them). Only once the MD&A has
      had an overview (overview_open): one that opens with its
      forward-looking statements and only then sets its title must still
      start the overview at that title.
    * Inside the auditor's report, its CAS sub-headings stay one range. The
      weekly report reads the first three chunks of each auditor_report
      range for 'material uncertainty' and 'going concern'; a range opened
      at 'Auditor's Responsibilities for the Audit' would put CAS 570's
      boilerplate ('whether a material uncertainty exists ... going
      concern') in front of it and flag every audited filing. The
      going-concern paragraph is the exception: its own range, so it is
      always read.
    """
    live_type = live_type or ''
    if (verdict_type == 'mda_overview' and live_type.startswith('mda_') and overview_open
            and is_mda_title(line)):
        return True
    if (verdict_type == 'auditor_report' and live_type == 'auditor_report'
            and not _GOING_CONCERN_HEADING.search(line)):
        return True
    return False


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
    # Whether the MD&A has had its overview yet (see _same_section).
    overview_open = False

    def _open(section_type: str, heading: str, index: int):
        nonlocal current_type, current_heading, overview_open
        overview_open = overview_open or section_type == 'mda_overview'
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
        live_type = current_type
        overview_open = overview_open or current_type == 'mda_overview'
        for offset, line in _candidate_lines(text):
            verdict = classify_heading(line, in_statements=in_statements,
                                       in_mda=(live_type or '').startswith('mda_'),
                                       in_notes=live_type == 'notes')
            if verdict:
                if _same_section(verdict[0], line, live_type, overview_open):
                    continue
                found.append((offset, verdict[0], verdict[1]))
                live_type = verdict[0]
                overview_open = overview_open or verdict[0] == 'mda_overview'
                in_statements = verdict[0] in FS_TYPES

        # section_title comes from the chunker's '##' line, so judge it as a
        # markdown heading: a long company-name prefix must not read as prose.
        title_verdict = (classify_heading('## ' + section_title, in_statements=in_statements,
                                          in_mda=(live_type or '').startswith('mda_'),
                                          in_notes=live_type == 'notes')
                         if section_title else None)
        if title_verdict and _same_section(title_verdict[0], '## ' + section_title, live_type,
                                           overview_open):
            title_verdict = None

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
        by_table = None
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
        elif (opens_with_heading and not is_mda_doc and not in_mda
              and chunk_type in _STATEMENT_TYPES):
            # A statement heading over another statement's table: the rows
            # win when they are unambiguous (table_overrules_heading). The
            # heading still governs what follows — it was the next page's.
            by_rows = table_overrules_heading(text, chunk_type)
            if by_rows:
                chunk_type, chunk_heading = by_rows, f'{by_rows} (from table rows)'
        if by_table and chunk_type == by_table:
            # The rows make this chunk a statement, so an MD&A-looking line
            # inside it is a cross-reference in the table ('Subsequent events
            # - Note 21' in Heliostar 1206's balance sheet), not a section:
            # followed, it made the next statements MD&A and switched the
            # table fallback off for them.
            found = [f for f in found if not f[1].startswith('mda_')]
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


# The MD&A sections a news release or a transcript does not have. A
# release clears 'two MD&A section types' on 'Qualified Person' plus an
# overview or exploration heading; it has no results or liquidity section.
_CORE_MDA_TYPES = frozenset({'mda_results', 'mda_liquidity', 'mda_share_data', 'mda_related_party'})
_MAIN_STATEMENTS = frozenset({'balance_sheet', 'income_statement', 'cash_flow'})


def _reads_as_mda(texts: Sequence[str], types: set) -> bool:
    """An MD&A title set as a heading in the opening chunks, or two core MD&A sections."""
    if len(types & _CORE_MDA_TYPES) >= 2:
        return True
    return any(is_mda_title(line) for text in texts[:12] for _, line in _candidate_lines(text or ''))


def audit_document(doc_kind: str, texts: Sequence[str],
                   ranges: Sequence[Dict]) -> Tuple[bool, str, str]:
    """
    (ok, reason, mismatch) for a processed financial document.

    ok says whether the text is a financial filing at all; mismatch, when
    not empty, says it is the other kind of filing than the catalogue row
    claims. Evidence is headings and statement tables — the classifier's
    ranges — never a phrase in prose: 'balance sheet' anywhere in the text
    let transcripts and MD&As pass as statements, and the auditor's
    sentence naming the MD&A let statements pass as an MD&A (Aston Bay 10).
    A statements row whose text is an MD&A, or the reverse, is accepted and
    flagged instead of rejected: 14-16 real MD&As are catalogued as
    statements (Freegold 1272, Nuvau 1407, Tinka 6037), and they are the
    filings, only mis-kinded.
    """
    joined = ' '.join(texts[:12])
    meaningful = len(_IMAGE_MARKER.sub('', joined).strip())
    if meaningful < 400:
        return False, f'contains no searchable text ({meaningful} chars beyond image markers)', ''
    types = {r['section_type'] for r in ranges}
    if doc_kind in ('annual_fs', 'interim_fs'):
        if types & _MAIN_STATEMENTS:
            return True, 'statement headings present', ''
        if _reads_as_mda(texts, types):
            return True, 'reads as an MD&A', 'catalogued as financial statements, but the text is an MD&A'
        return False, 'no balance sheet, income statement or cash-flow statement found', ''
    if doc_kind in ('annual_mda', 'interim_mda'):
        if _reads_as_mda(texts, types):
            return True, 'MD&A headings present', ''
        if types & _MAIN_STATEMENTS:
            return True, 'reads as financial statements', \
                'catalogued as an MD&A, but the text is financial statements'
        return False, 'no MD&A title and fewer than two core MD&A sections found', ''
    ok, reason = document_looks_financial(doc_kind, texts, ranges)
    return ok, reason, ''


def document_looks_financial(doc_kind: str, texts: Sequence[str],
                             ranges: Sequence[Dict]) -> Tuple[bool, str]:
    """
    Post-processing audit: does the extracted text read as the filing the
    link said it was? Mirrors the technical pipeline's morning audit, which
    reverts announcement PDFs that slipped through the URL gates. See
    audit_document for the statements and MD&A kinds.
    """
    if doc_kind in ('annual_fs', 'interim_fs', 'annual_mda', 'interim_mda'):
        ok, reason, _ = audit_document(doc_kind, texts, ranges)
        return ok, reason
    joined = ' '.join(texts[:12])
    meaningful = len(_IMAGE_MARKER.sub('', joined).strip())
    if meaningful < 400:
        return False, f'contains no searchable text ({meaningful} chars beyond image markers)'
    types = {r['section_type'] for r in ranges}
    if doc_kind == 'annual_report':
        if _STATEMENT_ANY.search(' '.join(texts)) or _MDA_INTRO.search(' '.join(texts)) \
                or {t for t in types if t.startswith('mda_')}:
            return True, 'financial content present'
        return False, 'no statements or MD&A content found'
    return True, 'not audited for this kind'
