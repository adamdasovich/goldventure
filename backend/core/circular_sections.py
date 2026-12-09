"""
What a processed information circular says, read from its chunks.

Four readers, all regex over the GPU's text, no model calls:

  classify_circular_chunks   chunk ranges by subject (executive compensation,
                             director nominees, governance, ...), from the
                             headings the structured chunker keeps in
                             DocumentChunk.section_title. A chunk under a
                             sub-heading no pattern names ("Base Salary")
                             stays in the section it sits in.
  audit_circular             is the text a circular at all (a notice of
                             meeting alone, a proxy form or a news release
                             linked as one is not).
  read_meeting_facts         the meeting date, record date, circular date
                             and meeting type from the opening pages.
  special_business_tags      the matters beyond the annual business put to
                             the vote, read from the notice of meeting.

Form 51-102F5 fixes what a circular contains but not its headings, so the
patterns are the wording juniors use; an unmatched heading is not a failure.
"""

import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from mcp_servers.financial_hunter import _dates_in, _dates_with_pos

# (section_type, heading pattern), tried in order: the first match wins, so
# the narrower subjects come before the broad ones that share words with them
# ("Securities Authorized for Issuance under Equity Compensation Plans" is
# equity plans, not compensation; "Compensation of Directors" is
# compensation, not the nominees).
SECTION_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ('special_business', re.compile(
        r'share\s+consolidation|consolidation\s+(?:of\s+(?:the\s+)?(?:common\s+)?shares|resolution)|'
        r'name\s+change|change\s+of\s+(?:the\s+)?(?:company[\'’]?s?\s+|corporation[\'’]?s?\s+)?name|'
        r'plan\s+of\s+arrangement|arrangement\s+resolution|the\s+arrangement|amalgamation|'
        r'continuance|special\s+business|special\s+resolution|control\s+person|'
        r'fairness\s+opinion|dissent(?:ing)?\s+rights|new\s+articles|alteration\s+of\s+(?:the\s+)?articles',
        re.IGNORECASE)),
    ('equity_plans', re.compile(
        r'securities\s+authori[sz]ed\s+for\s+issuance|equity\s+compensation\s+plan|'
        r'(?:stock|share)\s+option\s+plan|omnibus|equity\s+incentive|long[\s-]+term\s+incentive\s+plan|'
        r'restricted\s+share\s+unit|deferred\s+share\s+unit|performance\s+share\s+unit|'
        r'(?<![a-z])(?:rsu|dsu|psu)\s+plan|incentive\s+plan',
        re.IGNORECASE)),
    ('exec_comp', re.compile(
        r'executive\s+compensation|compensation\s+discussion|summary\s+compensation|'
        r'director\s+compensation|compensation\s+of\s+(?:directors|executive|named)|'
        r'named\s+executive\s+officers?|(?<![a-z])neos?(?![a-z])|incentive\s+plan\s+awards|'
        r'outstanding\s+(?:share[\s-]+based|option[\s-]+based)\s+awards|'
        r'compensation\s+(?:securities|excluding)|exercise\s+of\s+compensation\s+securities|'
        r'termination\s+and\s+change\s+of\s+control|employment,?\s+consulting\s+and\s+management\s+agreements|'
        r'pension\s+(?:plan\s+)?benefits|compensation\s+governance|oversight\s+and\s+description',
        re.IGNORECASE)),
    ('director_nominees', re.compile(
        r'election\s+of\s+directors|(?:director\s+)?nominees?|number\s+of\s+directors|'
        r'majority\s+voting|advance\s+notice|cease\s+trade\s+orders|bankruptc(?:y|ies)|'
        r'penalties\s+(?:or|and)\s+sanctions',
        re.IGNORECASE)),
    ('audit_committee', re.compile(
        r'audit\s+committee|external\s+auditor|appointment\s+(?:and\s+remuneration\s+)?of\s+(?:the\s+)?auditors?|'
        r're-?appointment\s+of\s+(?:the\s+)?auditors?|(?<![a-z])auditors?(?![a-z])|'
        r'audit\s+(?:fees|services)|pre-?approval\s+policies',
        re.IGNORECASE)),
    ('governance', re.compile(
        r'corporate\s+governance|board\s+of\s+directors|board\s+mandate|position\s+descriptions|'
        r'orientation\s+and\s+continuing\s+education|ethical\s+business\s+conduct|'
        r'nomination\s+of\s+directors|(?:board\s+)?assessments|diversity|term\s+limits|'
        r'other\s+(?:board\s+)?committees|directorships',
        re.IGNORECASE)),
    ('interests', re.compile(
        r'interest\s+of\s+(?:certain\s+persons|informed\s+persons|management|insiders)|'
        r'indebtedness\s+of\s+(?:directors|executive)|management\s+contracts|'
        r'interest\s+of\s+(?:directors|insiders)',
        re.IGNORECASE)),
    ('voting', re.compile(
        r'solicitation\s+of\s+proxies|appointment\s+(?:and\s+revocation\s+)?of\s+proxy|'
        r'revocation\s+of\s+proxies|voting\s+(?:of\s+proxies|securities|by\s+proxy|shares)|'
        r'exercise\s+of\s+discretion|non-?registered\s+(?:share)?holders|beneficial\s+(?:share)?holders|'
        r'registered\s+(?:share)?holders|principal\s+holders|record\s+date|quorum|'
        r'notice[\s-]*(?:and|&)[\s-]*access|voting\s+instructions|general\s+proxy\s+information|'
        r'proxy\s+information',
        re.IGNORECASE)),
    ('business', re.compile(
        r'particulars\s+of\s+matters|matters\s+to\s+be\s+acted\s+upon|business\s+of\s+the\s+meeting|'
        r'financial\s+statements|other\s+(?:matters|business)|approval\s+of',
        re.IGNORECASE)),
    ('front_matter', re.compile(
        r'notice\s+of\s+(?:(?:the\s+)?(?:annual|special)\s+)?(?:general\s+)?(?:and\s+special\s+)?meeting|'
        r'table\s+of\s+contents|letter\s+(?:to|from)|(?:chair|ceo|president)[\'’]?s?\s+(?:letter|message)|'
        r'dear\s+shareholders?',
        re.IGNORECASE)),
]

_HEADING_IN_TEXT = re.compile(r'^\s*#{1,6}\s*(.+)$', re.MULTILINE)


def heading_section(heading: str) -> Optional[str]:
    """The section a heading names, or None."""
    heading = (heading or '').strip()
    if not heading:
        return None
    for section_type, pattern in SECTION_PATTERNS:
        if pattern.search(heading):
            return section_type
    return None


def _chunk_heading(section_title: str, text: str) -> str:
    if section_title:
        return section_title
    m = _HEADING_IN_TEXT.search(text or '')
    return m.group(1).strip() if m else ''


def classify_circular_chunks(chunks: Sequence[Tuple[int, str, str]]) -> List[Dict]:
    """
    Chunk ranges from (chunk_index, section_title, text) rows, in order.

    A chunk takes the section its heading names; a heading that names none
    keeps the section of the chunk before it (a sub-heading of it); the
    chunks before any named heading are front matter.
    """
    ranges: List[Dict] = []
    current = 'front_matter'
    current_heading = ''
    for index, section_title, text in chunks:
        heading = _chunk_heading(section_title, text)
        named = heading_section(heading)
        if named:
            current, current_heading = named, heading
        if ranges and ranges[-1]['section_type'] == current \
                and ranges[-1]['last_chunk_index'] == index - 1:
            ranges[-1]['last_chunk_index'] = index
            continue
        ranges.append({
            'section_type': current,
            'heading': current_heading[:300],
            'first_chunk_index': index,
            'last_chunk_index': index,
        })
    return ranges


def section_map(ranges: Iterable[Dict]) -> Dict[int, str]:
    """chunk_index -> section_type."""
    out: Dict[int, str] = {}
    for r in ranges:
        for i in range(r['first_chunk_index'], r['last_chunk_index'] + 1):
            out[i] = r['section_type']
    return out


# --------------------------------------------------------------------------
# Content audit
# --------------------------------------------------------------------------

# How much of the opening is read: a circular names itself on its cover or
# in the notice of meeting, both on the first pages. The meeting facts read
# the first OPENING_CHUNKS chunks; the audit reads the first OPENING_CHARS
# characters, however many chunks they take (_opening_text, 2026-12-02).
OPENING_CHUNKS = 6
OPENING_CHARS = 20000
MIN_TEXT_CHARS = 1500


def _opening_text(texts: Sequence[str], limit: int = OPENING_CHARS) -> str:
    """The text's first `limit` characters, across as many chunks as that takes.

    A chunk can be a few characters: Altius's 2026 circular (circular 55,
    held on 2026-12-02) opens with an image marker (14 characters), its name
    as a heading (30), the notice of meeting in five pieces, and names
    itself ("the accompanying Corporation's management information
    circular") in its eighth chunk, 2,056 characters in. The first six
    chunks held 1,842 characters, so a count of chunks never reached it."""
    parts, size = [], 0
    for text in texts:
        if size >= limit:
            break
        text = text or ''
        parts.append(text)
        size += len(text) + 1
    return ' '.join(parts)[:limit]

_NAMES_ITSELF = re.compile(
    r'information\s+circular|proxy\s+circular|management\s+circular|proxy\s+statement|'
    r'circulaire(?:\s+d[\'’]information|\s+de\s+sollicitation)',
    re.IGNORECASE,
)
# An ASX company's circular is a notice of meeting with an explanatory
# statement (or memorandum) and never says "circular": Mithril's 2025 AGM
# papers (circular 354, 221,306 characters, posted on its Canadian site
# under "Notice of Meeting & Information Circular") were held on 2026-12-09
# and read by the owner as its circular. Both names are wanted: a Canadian
# notice of meeting alone carries no explanatory statement.
_ASX_NOTICE = re.compile(
    r'notice\s+of\s+(?:(?:annual|extraordinary|special)\s+)?general\s+meeting', re.IGNORECASE)
_EXPLANATORY = re.compile(r'explanatory\s+(?:statement|memorandum)', re.IGNORECASE)
_PROXY_BUSINESS = re.compile(
    r'solicitation\s+of\s+proxies|proxies\s+(?:are|is)\s+being\s+solicited|form\s+of\s+proxy|'
    r'proxyholder|record\s+date|meeting\s+of\s+(?:the\s+)?(?:share|unit)holders|'
    r'(?:annual|special)\s+(?:general\s+)?meeting|sollicitation\s+de\s+procurations|'
    r'assembl[ée]e\s+(?:g[ée]n[ée]rale\s+)?(?:annuelle|extraordinaire)',
    re.IGNORECASE,
)
_RELEASE_OPENING = re.compile(
    r'(?:news\s+release|press\s+release|for\s+immediate\s+release)', re.IGNORECASE)


def audit_circular(texts: Sequence[str]) -> Tuple[bool, str]:
    """
    (ok, reason). A circular names itself and the business of soliciting
    proxies in its opening pages; a news release announcing one names it too,
    and is refused when it opens as a release and is short.
    """
    total = sum(len(t or '') for t in texts)
    if total < MIN_TEXT_CHARS:
        return False, f'has {total} characters of text (image-only, or not a circular)'
    opening = _opening_text(texts)
    if not (_NAMES_ITSELF.search(opening) or (_ASX_NOTICE.search(opening) and _EXPLANATORY.search(opening))):
        return False, 'does not call itself an information circular in its opening pages'
    if not _PROXY_BUSINESS.search(opening):
        return False, 'names a circular but no meeting or proxy solicitation in its opening pages'
    if _RELEASE_OPENING.search(opening[:600]) and len(texts) < 8:
        return False, 'reads as a news release about a circular'
    return True, ''


# --------------------------------------------------------------------------
# Meeting facts
# --------------------------------------------------------------------------

# "is currently scheduled to take place in person at ... on December 17,
# 2026" (Solstice, 2026-12-02) and "shall be held" say it as well.
_HELD = re.compile(r'(?:to\s+be|will\s+be|shall\s+be|is\s+being|being)\s+held\b|'
                   r'(?:to|will|shall)\s+take\s+place\b|se\s+tiendra|aura\s+lieu',
                   re.IGNORECASE)
_CIRCULAR_DATED = re.compile(
    r'(?:this\s+(?:management\s+)?(?:information\s+|proxy\s+)?circular\s+is\s+dated|'
    r'(?:information\s+)?(?:contained\s+)?(?:herein|in\s+this\s+(?:management\s+)?(?:information\s+)?circular)'
    r'\s+is\s+(?:given\s+)?(?:as\s+)?(?:of|at)|dated\s+(?:as\s+)?(?:of|at)?)',
    re.IGNORECASE,
)
_KIND_ANNUAL_SPECIAL = re.compile(
    # '&amp;': Docling writes the ampersand as its entity (Magma Silver's
    # "Annual General &amp; Special Meeting", circular 352, 2026-12-09).
    r'annual\s+(?:general\s+)?(?:and|&amp;|&)\s+special\s+(?:general\s+)?meeting|annual\s+general\s+and\s+special|'
    r'assembl[ée]e\s+(?:g[ée]n[ée]rale\s+)?annuelle\s+et\s+extraordinaire',
    re.IGNORECASE,
)
_KIND_SPECIAL = re.compile(
    r'special\s+(?:general\s+)?meeting|assembl[ée]e\s+(?:g[ée]n[ée]rale\s+)?extraordinaire', re.IGNORECASE)
_KIND_ANNUAL = re.compile(
    r'annual\s+(?:general\s+)?meeting|assembl[ée]e\s+(?:g[ée]n[ée]rale\s+)?annuelle', re.IGNORECASE)

# How far after the cue the date may sit ("...to be held at the offices of
# X, Suite 1500, 625 Howe Street, Vancouver, British Columbia on Thursday,
# June 18, 2026 at 10:00 a.m.").
_HELD_WINDOW = 320
_DATED_WINDOW = 80


# A date the text gives as the end of a period is not the meeting's: Nobel's
# notice reads "The Meeting is being held for the following purposes: 1. To
# receive the audited financial statements ... for the financial year ended
# December 31, 2025", and that was stored as its 2026 meeting (2026-12-02).
_PERIOD_ENDED = re.compile(r'\b(?:ended|ending)\s*(?:on\s+)?$', re.IGNORECASE)


def _date_after(pattern: re.Pattern, text: str, window: int, skip: Optional[re.Pattern] = None):
    for m in pattern.finditer(text):
        segment = text[m.end():m.end() + window]
        for pos, day in _dates_with_pos(segment):
            if skip is not None and skip.search(segment[max(0, pos - 30):pos]):
                continue
            return day
    return None


# The record date (2026-12-02). It was read like the meeting date, the first
# date within 160 characters after "record date" or "close of business on",
# in the first six chunks: 9 of the first 49 processed circulars had one.
# Three things missed it. The sentence often puts the date first ("have
# fixed November 9, 2026, as the record date", "issued and outstanding as at
# May 15, 2026 (the "Record Date")"); a long sentence puts it past the window
# (Revival's "The record date for the determination of Shareholders entitled
# to ... thereof is September 29, 2026"); and the notice or the voting section
# that states it is often past the sixth chunk or the first 20,000 characters
# (New Found Gold, ATEX, Aldebaran). Two read wrong: Revival's 2025 circular
# and K2's took the meeting day itself.
#
# Now: the first sentence, in the first RECORD_CHARS characters, that names
# a record ("record date", "of record") and holds a date within
# RECORD_REACH characters of that cue; the date just before a "(the "Record
# Date")" definition, else the date nearest the cue. A date the meeting does
# not follow by RECORD_LEAD_DAYS is passed over: NI 54-101 sets the record
# date 30 to 60 days before the meeting, and a date on or after it is the
# meeting's or a typo ("shareholders of record on the close of business on
# the July 29, 2026", K2's meeting day).
RECORD_CHARS = 60000
RECORD_REACH = 260
RECORD_LEAD_DAYS = (10, 90)
_RECORD_CUE = re.compile(r'record\s+date|of\s+record\b|date\s+de\s+r[ée]f[ée]rence', re.IGNORECASE)
_RECORD_DEFINED = re.compile(
    r'\(\s*(?:the\s+|la\s+)?["“”\']?\s*(?:record\s+date|date\s+de\s+r[ée]f[ée]rence)\s*["“”\']?\s*\)',
    re.IGNORECASE)
# "the 20th day of May, 2026" (Almadex) reads as "20 May, 2026", and
# "November 10 th , 2026" (Solstice) as "November 10, 2026".
_DAY_OF = re.compile(r'\b(\d{1,2})(?:st|nd|rd|th)?\s+day\s+of\s+', re.IGNORECASE)
_ORDINAL_GAP = re.compile(r'\b(\d{1,2})\s+(?:st|nd|rd|th)\b\s*(?=,|\s\d{4})', re.IGNORECASE)
# A sentence that never says "record" but sets it all the same: "Persons who
# are registered shareholders at the close of business on May 20, 2025, will
# be entitled to receive notice of and vote at the Meeting" (Alaska Silver).
_CLOSE_OF_BUSINESS = re.compile(r'close\s+of\s+business\s+on', re.IGNORECASE)
_ENTITLED = re.compile(r'entitled\s+to\s+(?:receive\s+)?(?:notice|vote|have)', re.IGNORECASE)
_SENTENCE_BREAK = re.compile(r'(?<=[.;])\s+(?=[A-Z"“(#])|\s(?=#{1,6}\s)')


def read_record_date(texts: Sequence[str], meeting_date=None):
    """The record date the circular states, or None. `meeting_date`, when
    known, rules out a date it does not follow by RECORD_LEAD_DAYS."""
    text = ' '.join(_opening_text(texts, RECORD_CHARS).split())
    text = _ORDINAL_GAP.sub(r'\1', _DAY_OF.sub(r'\1 ', text))
    for sentence in _SENTENCE_BREAK.split(text):
        cues = list(_RECORD_CUE.finditer(sentence))
        if not cues and _ENTITLED.search(sentence):
            cues = list(_CLOSE_OF_BUSINESS.finditer(sentence))
        if not cues:
            continue
        dated = [(pos, day) for pos, day in _dates_with_pos(sentence) if day]
        if not dated:
            continue
        defined = _RECORD_DEFINED.search(sentence)
        before = [(pos, day) for pos, day in dated if defined and pos < defined.start()
                  and defined.start() - pos <= RECORD_REACH]
        if before:
            pick = before[-1][1]
        else:
            near = [(min(abs(pos - c.start()) for c in cues), day) for pos, day in dated]
            reach, pick = min(near, key=lambda kv: kv[0])
            if reach > RECORD_REACH:
                continue
        if meeting_date:
            lead = (meeting_date - pick).days
            if not RECORD_LEAD_DAYS[0] <= lead <= RECORD_LEAD_DAYS[1]:
                continue
        return pick
    return None


def _meeting_kind(text: str) -> str:
    if _KIND_ANNUAL_SPECIAL.search(text):
        return 'annual_special'
    if _KIND_ANNUAL.search(text):
        return 'annual'
    if _KIND_SPECIAL.search(text):
        return 'special'
    return 'unknown'


def read_meeting_facts(texts: Sequence[str]) -> Dict:
    """
    {'meeting_date', 'record_date', 'circular_date', 'kind'} from the opening
    pages; any of them None / 'unknown' when the text does not say.
    """
    opening = ' '.join(' '.join((t or '').split()) for t in texts[:OPENING_CHUNKS])[:OPENING_CHARS]
    kind = _meeting_kind(opening)
    if kind == 'unknown':
        # The first six chunks can be the cover's images and glyph runs
        # (Mithril's circular 354, 2026-12-09: its notice heading is past
        # them); then the kind is read over the audit's opening.
        kind = _meeting_kind(' '.join(_opening_text(texts).split()))
    meeting_date = _date_after(_HELD, opening, _HELD_WINDOW, skip=_PERIOD_ENDED)
    if meeting_date is None:
        # The notice can sit past the sixth chunk, as the record date's does:
        # Scorpio's, Solstice's and Sranan's circulars had no meeting date
        # until it was read over the first RECORD_CHARS (2026-12-02).
        wider = ' '.join(_opening_text(texts, RECORD_CHARS).split())
        meeting_date = _date_after(_HELD, wider, _HELD_WINDOW, skip=_PERIOD_ENDED)
    return {
        'meeting_date': meeting_date,
        'record_date': read_record_date(texts, meeting_date),
        'circular_date': _date_after(_CIRCULAR_DATED, opening, _DATED_WINDOW),
        'kind': kind,
    }


# --------------------------------------------------------------------------
# Special business
# --------------------------------------------------------------------------

SPECIAL_BUSINESS_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ('consolidation', re.compile(
        r'share\s+consolidation|consolidat\w*\s+(?:of\s+)?(?:all\s+of\s+)?(?:the\s+)?(?:company[\'’]s\s+|'
        r'corporation[\'’]s\s+)?(?:issued\s+and\s+outstanding\s+)?(?:common\s+)?shares', re.IGNORECASE)),
    ('name_change', re.compile(
        r'name\s+change|chang\w*\s+(?:of\s+)?(?:the\s+)?(?:company[\'’]s\s+|corporation[\'’]s\s+)?name',
        re.IGNORECASE)),
    ('arrangement', re.compile(r'plan\s+of\s+arrangement|arrangement\s+resolution', re.IGNORECASE)),
    ('amalgamation', re.compile(r'amalgamation', re.IGNORECASE)),
    ('continuance', re.compile(
        r'continuance|continu\w+\s+(?:the\s+)?(?:company|corporation)\s+(?:out\s+of|into|under|from)',
        re.IGNORECASE)),
    ('omnibus_plan', re.compile(
        r'omnibus|equity\s+incentive\s+plan|long[\s-]+term\s+incentive\s+plan|'
        r'(?:restricted|deferred|performance)\s+share\s+unit\s+plan', re.IGNORECASE)),
    ('option_plan', re.compile(r'(?:stock|share)\s+option\s+plan', re.IGNORECASE)),
    ('control_person', re.compile(r'control\s+person', re.IGNORECASE)),
    ('articles', re.compile(
        r'(?:alter|amend)\w*\s+(?:to\s+)?(?:the\s+)?(?:company[\'’]s\s+|corporation[\'’]s\s+)?articles|'
        r'new\s+articles|adopt\w*\s+(?:new\s+)?(?:by-?laws?|articles)', re.IGNORECASE)),
]

# The notice of meeting lists the business; past the first few chunks every
# circular describes its option plan whether or not the meeting votes on it.
NOTICE_CHUNKS = 3


def special_business_tags(chunks: Sequence[Tuple[int, str, str]], ranges: Sequence[Dict]) -> List[str]:
    """
    Tags for the matters beyond the annual business, from the notice of
    meeting (the front matter, or the first NOTICE_CHUNKS chunks when no
    front matter was classified) and the headings of special-business
    sections. Sorted, no duplicates.
    """
    by_index = {i: (title or '', text or '') for i, title, text in chunks}
    front = [r for r in ranges if r['section_type'] == 'front_matter']
    notice_indexes: List[int] = []
    for r in front:
        notice_indexes.extend(range(r['first_chunk_index'], r['last_chunk_index'] + 1))
    if not notice_indexes:
        notice_indexes = [i for i, _, _ in chunks[:NOTICE_CHUNKS]]
    notice_indexes = notice_indexes[:NOTICE_CHUNKS * 2]
    text = ' '.join(by_index.get(i, ('', ''))[1] for i in notice_indexes)
    text += ' ' + ' '.join(r['heading'] for r in ranges if r['section_type'] == 'special_business')
    text = ' '.join(text.split())
    return sorted({tag for tag, pattern in SPECIAL_BUSINESS_PATTERNS if pattern.search(text)})
