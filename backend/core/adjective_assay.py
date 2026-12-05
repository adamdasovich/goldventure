"""The Adjective Assay: how much of a release's language is promotion and how
much is measured, sourced fact (the "Socrates Personality Layer" doc, section
5; 2026-12-05). One score per release, 0 to 100:

    score = 100 x P / (P + E)

P, promotion: hits from a lexicon in four groups (superlatives, certainty,
comparison, value claims, plus the Core Shack's BANNED_PHRASES). A hit in the
headline counts double. A hit within 12 words of a figure with a unit counts
half: it is backed.

E, evidence: figures with units (g/t, %, m, oz, Mt, C$, US$ ...), table
rows, a named Qualified Person with NI 43-101, a named assay lab, a QA/QC
paragraph.

The text is the stored body when it reads like a release and runs at least
MIN_WORDS words, less the forward-looking statements, the "About {company}"
paragraph, the contact block and the exchange's disclaimer; the Qualified
Person's paragraph is evidence and scores no promotion. The CEO's quote
stays in. Words inside the company's own names or its projects' names on
file are not hits: the news guard's lesson (a gambling vocabulary hit 101
real headlines: the Casino project, the Blackjack deposit, Surebet), and
"Tier One Silver" must not score its own name.

The score describes the text of one release, never the company: bands are
percentiles of the scores of every release on file (`band_for`), so a band
says where a release sits among its peers.

Pure functions: `assay(text, headline, names)` takes no database.
"""
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

VERSION = 1
MIN_WORDS = 300
# An assay needs a sample: a text with fewer things counted, promotion and
# evidence together, gets no score. Set from the third replay; without it a
# management release with one "world-class" in a biography and no figure
# scored 100, the top band.
MIN_POINTS = 5
NEAR_FIGURE_WORDS = 12

# ---------------------------------------------------------------------------
# The lexicon (doc section 5, "Scoring" 2). Each entry: (group, label, regex).
# ---------------------------------------------------------------------------

_MAJORS = r'(?:barrick|newmont|agnico(?:[- ]eagle)?|kinross|teck|freeport|rio tinto|bhp|glencore|anglo american|' \
          r'first quantum|lundin|ivanhoe|kirkland|osisko|great bear|voisey(?:\'s)? bay|eskay creek)'

# Narrowed by the first replay over the 25,929 stored texts (2026-12-05,
# `r7_assay_replay.py`): each word is counted only in the sense the doc
# means. "outstanding" is praise only as "an outstanding ..." or said of a
# result or an asset (as a count, "issued and outstanding", "outstanding
# options, payments, assays", it was most of 766 hits); "set to" only with
# a claim after it ("set to become"), not a schedule ("set to begin") or an
# instrument ("set to 50 kV"); "will become" only with a claim after it
# ("will become a leading producer", "another success story"), since the
# second replay found it mostly plain ("will become the operator", "a
# reporting issuer", "an insider", "a Special Advisor"); "tier-one" not the
# exchange's listing tier; "exceptional" not "exceptional circumstances".
_OUTSTANDING = (r'\ban outstanding\b(?!\s+(?:balance|amount|loan|debt|obligation|payment|invoice|principal|'
                r'claim|share|option|warrant|note|debenture|fee|interest|order|issue|item|matter|sum|basis))'
                r'|\boutstanding\s+(?:opportunit(?:y|ies)|assets?|team|discover(?:y|ies)|success|progress|'
                r'performance|potential|exploration|geology|grades?|intercepts?|intersections?|continuity|'
                r'metallurgy|recover(?:y|ies)|economics|land package|project|property|deposit)\b'
                r'|\b(?:results?|grades?|intercepts?|intersections?|drilling|recover(?:y|ies)|assets?|team)\s+'
                r'(?:is|are|was|were|ha(?:ve|s) been)\s+(?:truly\s+|simply\s+|absolutely\s+)?outstanding\b')
_WILL_BECOME_CLAIM = (r'(?:another |a |an |the |one of the )?(?:(?:new |next )?(?:leading|major|significant|'
                      r'world|premier|tier|top|dominant|key|cornerstone|pre-?eminent|largest|biggest|best|global|'
                      r'powerhouse|flagship|leader|giant|mid-tier)\b|(?:[\w-]+\s+){0,3}success story|breadbasket)')

LEXICON: List[Tuple[str, str, str]] = [
    ('superlative', 'exceptional', r'\bexceptional(?:ly)?\b(?!\s+circumstances?)'),
    ('superlative', 'outstanding', _OUTSTANDING),
    ('superlative', 'world-class', r'\bworld[- ]class\b'),
    ('superlative', 'tier-one', r'(?<!TSXV as a “)(?<!TSXV as a ")\btier[- ](?:one|1)\b'
                                r'(?!["”]?\s+(?:issuer|company|listing|status|mining issuer))'),
    ('superlative', 'district-scale', r'\bdistrict[- ]scale\b'),
    ('superlative', 'transformational', r'\btransformationa?l\b|\btransformative\b'),
    ('superlative', 'unprecedented', r'\bunprecedented\b'),
    ('certainty', 'poised to', r'\bpoised to\b'),
    ('certainty', 'set to', r'\bset to (?:become|emerge|transform|redefine|dominate|lead the|deliver)\b'),
    ('certainty', 'will become', r'\bwill become\s+' + _WILL_BECOME_CLAIM),
    ('comparison', 'the next major', r'\bthe next ' + _MAJORS + r'\b'),
    ('comparison', 'rivals', r'\brivals\b'),
    ('value', 'undervalued', r'\bundervalued\b'),
    ('value', 'unlock value', r'\bunlock(?:s|ed|ing)?\b[^.]{0,30}?\bvalue\b'),
    ('value', 're-rate', r'\bre-?rat(?:e|ed|ing)\b'),
    ('value', 'significant upside', r'\bsignificant upside\b'),
]

# The Core Shack's refused phrases that read the same in a release. Left
# out after the replay: "guarantee" (1,171 hits, nearly all "not guarantees
# of future performance" and "no guarantee that Inferred ... will be
# converted"), "risk-free" (the Black-Scholes risk-free interest rate),
# "moon" (Blue Moon Metals and Moon River Capital, other issuers' names),
# "\d+x" (hole numbers such as TM25-186X, the Frankfurt symbol 48X) and
# "explosive" (explosive breccia; an explosives maker's products).
_BANNED_LEFT_OUT = (r'\bguarantee[ds]?\b', r'\brisk[- ]free\b', r'\bmoon\b', r'\b\d+x\b', r'\bexplosive\b')


def _banned() -> List[Tuple[str, str, str]]:
    """The Core Shack's refused phrases, as value claims, less those the
    replay showed meaning something else in a release."""
    try:
        from core.views.core_shack import BANNED_PHRASES
    except Exception:  # noqa: BLE001
        return []
    return [('value', 'banned:' + p, p) for p in BANNED_PHRASES if p not in _BANNED_LEFT_OUT]


def lexicon() -> List[Tuple[str, str, re.Pattern]]:
    seen = set()
    out = []
    for group, label, pattern in [*LEXICON, *_banned()]:
        if pattern in seen:
            continue
        seen.add(pattern)
        out.append((group, label, re.compile(pattern, re.I)))
    return out


# ---------------------------------------------------------------------------
# Evidence (doc section 5, "Scoring" 3)
# ---------------------------------------------------------------------------

_NUM = r'\d[\d,]*(?:\.\d+)?'
FIGURE_RE = re.compile(
    r'(?:C\$|CA\$|CDN\$|US\$|A\$|AU\$|\$)\s?' + _NUM + r'(?:\s?(?:million|billion|thousand|[MBK])\b)?'
    r'|' + _NUM + r'\s?(?:g/t|gpt|g/tonne|grams per tonne|oz/t|opt|ppm|ppb|%|percent|Moz|koz|ounces|oz|'
    r'Mlbs?|lbs?|pounds|Mt|kt|tonnes|tons|tpd|t\b|km2|km²|km|metres|meters|m\b|ft|feet|mm|cm|ha|hectares)',
    re.I)
TABLE_ROW_MIN_NUMBERS = 3
_ANY_NUMBER = re.compile(r'(?<![\w.])\d[\d,]*(?:\.\d+)?')

_QP_RE = re.compile(r'qualified person', re.I)
_NI_RE = re.compile(r'(?:NI|National Instrument)\s*43[- ]101', re.I)
_QAQC_RE = re.compile(r'\bQA\s*/\s*QC\b|quality assurance|quality control', re.I)

# Fallback list of assay labs; the replay and the live scorer pass the
# services directory's names (ServiceProvider in the laboratories category)
# when the database is there.
LAB_NAMES = (
    'ALS', 'ALS Global', 'ALS Canada', 'ALS Minerals', 'SGS', 'Bureau Veritas', 'Activation Laboratories',
    'Actlabs', 'MSALABS', 'MSA Labs', 'Intertek', 'AGAT', 'Paragon Geochemical', 'TSL Laboratories',
    'Saskatchewan Research Council', 'SRC', 'American Assay Laboratories', 'Swastika Laboratories',
    'Accurassay', 'AuTec', 'Chrysos', 'Loring Laboratories', 'Eastern Analytical', 'Overburden Drilling Management',
)

# ---------------------------------------------------------------------------
# The text (doc section 5, "Scoring" 1)
# ---------------------------------------------------------------------------

_FLS_HEAD = re.compile(r'forward[- ]looking (?:statements?|information)|cautionary (?:note|statement)|'
                       r'safe harbou?r', re.I)
_DISCLAIMER = re.compile(r'neither (?:the )?(?:TSX|Canadian Securities Exchange|CSE)|'
                         r'regulation services provider|accepts? no responsibility for the adequacy', re.I)
_CONTACT = re.compile(r'^(?:for (?:further|more|additional) information|contact(?: information)?\s*:|'
                      r'investor (?:relations|contact)|media (?:relations|contact)|on behalf of the board)', re.I)
_CONTACT_DETAIL = re.compile(r'@|\(\d{3}\)\s?\d{3}|\b\d{3}[-. ]\d{3}[-. ]\d{4}\b|www\.', re.I)
_ABOUT = re.compile(r'^about\s+(?:the\s+)?\S.{1,80}$', re.I)
# "About the Storm Project" is the release's own matter, not the company's
# boilerplate.
_ABOUT_MATTER = re.compile(r'\b(?:project|property|properties|deposit|program|programme|drill|study|PEA|PFS|'
                           r'feasibility|offering|transaction|arrangement|financing|placement|acquisition|'
                           r'agreement|claims|district|belt|mine|results?|estimate|resource|merger|spin-?out|'
                           r'proposed|amalgamation)\b', re.I)
_QP_PARA = re.compile(r'qualified person|technical (?:information|disclosure|content)[^.]{0,80}'
                      r'(?:reviewed|approved|prepared)', re.I)
# From this far into the text (by characters) a line of the boilerplate
# ends the release: what follows it is boilerplate too.
TAIL_FROM = 0.35


@dataclass
class Cleaned:
    body: str            # what is scored for promotion and figures
    qp: str              # the Qualified Person's lines: evidence only
    dropped: Dict[str, int] = field(default_factory=dict)   # lines left out, by kind


def _boilerplate_kind(line: str) -> Optional[str]:
    words = len(line.split())
    if _FLS_HEAD.search(line[:200]):
        return 'fls'
    if _DISCLAIMER.search(line):
        return 'disclaimer'
    if _CONTACT.search(line) and (words <= 8 or _CONTACT_DETAIL.search(line)):
        return 'contact'
    if words <= 10 and _ABOUT.match(line) and not _ABOUT_MATTER.search(line):
        return 'about'
    return None


def _is_table_row(line: str) -> bool:
    if len(line) > 220:
        return False
    numbers = _ANY_NUMBER.findall(line)
    words = [w for w in line.split() if re.search(r'[A-Za-z]{3,}', w)]
    return len(numbers) >= TABLE_ROW_MIN_NUMBERS and len(numbers) >= len(words)


def clean(text: str) -> Cleaned:
    """The release without its boilerplate, line by line: most stored texts
    break paragraphs with a single newline (the first replay read them as
    one paragraph and dropped 8,548 whole releases as the exchange's
    disclaimer). Past TAIL_FROM of the text, a line of the forward-looking
    statements, the About paragraph, the contact block or the disclaimer
    ends the release: every line after it is left out but a table row (a
    table appended at the end) and the Qualified Person's lines. Before
    that, the line alone is left out, and the line after a heading of its
    own (About, forward-looking). A Qualified Person's line goes to `qp`:
    evidence, no promotion."""
    lines = [ln.strip() for ln in (text or '').replace('\r\n', '\n').split('\n')]
    lines = [ln for ln in lines if ln]
    total = sum(len(ln) for ln in lines) or 1
    body, qp = [], []
    dropped: Dict[str, int] = {}
    tail = None
    skip_next = None
    pos = 0
    for line in lines:
        frac = pos / total
        pos += len(line)
        if _QP_PARA.search(line) and _QP_RE.search(line):
            qp.append(line)
            dropped['qp'] = dropped.get('qp', 0) + 1
            continue
        if tail:
            if _is_table_row(line):
                body.append(line)
            else:
                dropped[tail] = dropped.get(tail, 0) + 1
            continue
        if skip_next:
            dropped[skip_next] = dropped.get(skip_next, 0) + 1
            skip_next = None
            continue
        kind = _boilerplate_kind(line)
        if kind:
            dropped[kind] = dropped.get(kind, 0) + 1
            if frac >= TAIL_FROM:
                tail = kind
            elif kind in ('about', 'fls') and len(line.split()) <= 10:
                skip_next = kind
            continue
        body.append(line)
    return Cleaned('\n'.join(body), '\n'.join(qp), dropped)


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

_DEFINED = re.compile(r'\(\s*(?:the\s+)?[“"]([^”"]{2,40})[”"]')
_GENERIC_TERMS = {'company', 'corporation', 'issuer', 'offering', 'transaction', 'arrangement', 'project'}


def defined_short_names(text: str, names: Iterable[str]) -> List[str]:
    """The release's own short name for its issuer, as it defines it near
    the top: Tier One Silver Inc. ("Tier One" or the "Company"). A quoted
    term in brackets every word of which is in one of the issuer's names.
    The third replay found Tier One Silver's year-end recap scoring eight
    "tier-one" hits on "Tier One" alone."""
    word_sets = [set(re.findall(r'[a-z0-9]+', n.lower())) for n in names if n]
    out = []
    for m in _DEFINED.finditer((text or '')[:2000]):
        term = m.group(1).strip()
        words = re.findall(r'[a-z0-9]+', term.lower())
        if words and term.lower() not in _GENERIC_TERMS and any(set(words) <= ws for ws in word_sets):
            out.append(term)
    return out


def mask_names(text: str, names: Iterable[str]) -> str:
    """Each name (the company's, its former names, its projects') with its
    letters and digits turned to underscores, longest first,
    case-insensitive: no lexicon word or figure inside a name is a hit, and
    every offset and word count stays that of the text."""
    out = text
    for name in sorted({n.strip() for n in names if n and len(n.strip()) >= 3}, key=len, reverse=True):
        pattern = re.compile(r'(?<!\w)' + re.escape(name) + r'(?!\w)', re.I)
        out = pattern.sub(lambda m: re.sub(r'\w', '_', m.group(0)), out)
    return out


# ---------------------------------------------------------------------------
# The assay
# ---------------------------------------------------------------------------

@dataclass
class Hit:
    group: str
    label: str
    text: str
    start: int           # offset in the scored text (body), or in the headline
    weight: float
    where: str           # 'headline' or 'body'
    backed: bool = False


@dataclass
class Result:
    score: Optional[float]
    promotion: float
    evidence: float
    hits: List[Hit]
    figures: int
    table_rows: int
    qp: bool
    lab: Optional[str]
    qaqc: bool
    words: int
    body_words: int
    reason: str = ''      # why no score: 'short', 'empty'
    body: str = ''        # the scored text, unmasked: hit offsets are in it
    figure_spans: List[Tuple[int, int]] = field(default_factory=list)

    def as_dict(self) -> Dict:
        return {
            'score': None if self.score is None else round(self.score, 1),
            'promotion': round(self.promotion, 2), 'evidence': round(self.evidence, 2),
            'figures': self.figures, 'table_rows': self.table_rows, 'qp': self.qp, 'lab': self.lab,
            'qaqc': self.qaqc, 'words': self.words, 'body_words': self.body_words, 'reason': self.reason,
            'hits': [{'group': h.group, 'label': h.label, 'text': h.text, 'start': h.start, 'weight': h.weight,
                      'where': h.where, 'backed': h.backed} for h in self.hits],
        }


_WORD = re.compile(r'\S+')


def _word_index(text: str) -> List[int]:
    """Start offset of every word, for distance in words."""
    return [m.start() for m in _WORD.finditer(text)]


def _nth_word(starts: List[int], offset: int) -> int:
    lo, hi = 0, len(starts)
    while lo < hi:
        mid = (lo + hi) // 2
        if starts[mid] <= offset:
            lo = mid + 1
        else:
            hi = mid
    return max(0, lo - 1)


def _promotion_hits(text: str, where: str, patterns) -> List[Hit]:
    hits: List[Hit] = []
    taken: List[Tuple[int, int]] = []
    for group, label, pattern in patterns:
        for m in pattern.finditer(text):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            hits.append(Hit(group, label, m.group(0), m.start(), 1.0, where))
    hits.sort(key=lambda h: h.start)
    return hits


_LAB_PATTERNS: Dict[Tuple[str, ...], Tuple[Optional[re.Pattern], Optional[re.Pattern]]] = {}


def _lab_patterns(labs: Sequence[str]):
    """Two patterns per list of labs, built once: the short names (ALS, SGS,
    SRC) as words in capitals only, the rest in any case."""
    key = tuple(labs)
    if key not in _LAB_PATTERNS:
        ordered = sorted(set(labs), key=len, reverse=True)
        short = [re.escape(x) for x in ordered if len(x) <= 4]
        long_ = [re.escape(x) for x in ordered if len(x) > 4]
        _LAB_PATTERNS[key] = (
            re.compile(r'(?<![\w-])(?:' + '|'.join(short) + r')(?![\w-])') if short else None,
            re.compile(r'(?<!\w)(?:' + '|'.join(long_) + r')(?!\w)', re.I) if long_ else None,
        )
    return _LAB_PATTERNS[key]


def _lab_named(text: str, labs: Sequence[str]) -> Optional[str]:
    short, long_ = _lab_patterns(labs)
    for pattern in (long_, short):
        m = pattern.search(text) if pattern else None
        if m:
            return m.group(0)
    return None


def _table_rows(text: str) -> int:
    return sum(1 for line in text.split('\n') if line.strip() and _is_table_row(line.strip()))


_PATTERNS = None


def assay(text: str, headline: str = '', names: Iterable[str] = (), labs: Sequence[str] = LAB_NAMES,
          min_words: int = MIN_WORDS, min_points: float = MIN_POINTS) -> Result:
    """The assay of one release. `names`: the company's names and its
    projects' (masked before scanning). Never raises on text."""
    global _PATTERNS
    if _PATTERNS is None:
        _PATTERNS = lexicon()
    words = len((text or '').split())
    if words < min_words:
        return Result(None, 0, 0, [], 0, 0, False, None, False, words, 0, 'short' if words else 'empty')
    names = list(names or ())
    names += defined_short_names(text, names)
    cleaned = clean(text)
    body = mask_names(cleaned.body, names)
    head = mask_names(headline or '', names)

    hits = [*_promotion_hits(head, 'headline', _PATTERNS), *_promotion_hits(body, 'body', _PATTERNS)]
    figure_spans = [(m.start(), m.end()) for m in FIGURE_RE.finditer(body)]
    starts = _word_index(body)
    figure_words = sorted({_nth_word(starts, s) for s, _ in figure_spans})
    for h in hits:
        if h.where == 'headline':
            h.weight = 2.0
            continue
        at = _nth_word(starts, h.start)
        # Backed: a figure with a unit within 12 words either side.
        lo, hi = 0, len(figure_words)
        while lo < hi:
            mid = (lo + hi) // 2
            if figure_words[mid] < at - NEAR_FIGURE_WORDS:
                lo = mid + 1
            else:
                hi = mid
        if lo < len(figure_words) and figure_words[lo] <= at + NEAR_FIGURE_WORDS:
            h.weight, h.backed = 0.5, True
    promotion = sum(h.weight for h in hits)

    whole = f"{cleaned.body}\n\n{cleaned.qp}"
    qp = bool(cleaned.qp and _QP_RE.search(cleaned.qp) and _NI_RE.search(whole))
    lab = _lab_named(whole, labs)
    qaqc = bool(_QAQC_RE.search(whole))
    table_rows = _table_rows(cleaned.body)
    evidence = len(figure_spans) + table_rows + int(qp) + int(lab is not None) + int(qaqc)
    total = promotion + evidence
    thin = total == 0 or total < min_points
    score = None if thin else 100.0 * promotion / total
    reason = '' if not thin else ('empty' if total == 0 else 'thin')
    return Result(score, promotion, evidence, hits, len(figure_spans), table_rows, qp, lab, qaqc,
                  words, len(cleaned.body.split()), reason, cleaned.body, figure_spans)


# ---------------------------------------------------------------------------
# Bands (doc section 5, "Visual"): percentiles of every score on file
# ---------------------------------------------------------------------------

BANDS = (
    # (upper percentile, assay label (Medium, the pick), plain label (Subtle))
    (50, 'Below detection limit', 'Mostly figures'),
    (80, 'Trace', 'Figures with commentary'),
    (95, 'Anomalous', 'Adjective-forward'),
    (100, 'Ore grade', 'More adjectives than assays'),
)


def band_for(score: Optional[float], cutoffs: Sequence[float]) -> Optional[int]:
    """The band index (0 to 3) of `score` given the scores at the 50th, 80th
    and 95th percentiles of the replay. A score of 0 is always band 0."""
    if score is None:
        return None
    if score <= 0:
        return 0
    for i, cut in enumerate(cutoffs):
        if score <= cut:
            return i
    return len(cutoffs)


# ---------------------------------------------------------------------------
# On file: the names, the labs, the stored scores and the bands
# ---------------------------------------------------------------------------

def names_for(company_ids: Iterable[int]) -> Dict[int, set]:
    """Each company's name, its short form, its former names and its
    projects' names."""
    from core.models import Company, Project
    from core.socrates_wit import short_name
    out: Dict[int, set] = {}
    ids = list(set(company_ids))
    for c in Company.objects.filter(id__in=ids).only('id', 'name', 'former_names'):
        bucket = out.setdefault(c.id, set())
        bucket.update([c.name, short_name(c), *c.former_names_list])
    for cid, name in Project.objects.filter(company_id__in=ids).values_list('company_id', 'name'):
        if name:
            out.setdefault(cid, set()).add(name)
    return out


def labs_on_file() -> List[str]:
    """LAB_NAMES and every name and alias of a firm in the services
    directory's laboratories branch."""
    labs = set(LAB_NAMES)
    try:
        from django.db.models import Q
        from core.models import ServiceProvider, ServiceProviderAlias
        ids = list(ServiceProvider.objects.filter(Q(categories__slug='laboratories')
                                                  | Q(categories__parent__slug='laboratories'))
                   .values_list('id', flat=True).distinct())
        labs.update(ServiceProvider.objects.filter(id__in=ids).values_list('name', flat=True))
        labs.update(ServiceProviderAlias.objects.filter(provider_id__in=ids).values_list('alias', flat=True))
    except Exception:  # noqa: BLE001
        pass
    return sorted(x for x in labs if x)


def _scorable(text: str) -> bool:
    from core.news_bodies import reads_like_release
    return reads_like_release(text)


def due_q():
    """Rows the sweep scores: a stored text, not rejected, and never scored
    with this VERSION or checked again since it was scored."""
    from django.db.models import F, Q
    return (Q(full_text__gt='') & ~Q(body_status='rejected')
            & (Q(assay_version__isnull=True) | ~Q(assay_version=VERSION)
               | Q(body_checked_at__gt=F('assay_scored_at'))))


def score_rows(limit: int = 500, ids: Optional[Iterable[int]] = None, apply: bool = True) -> Dict[str, int]:
    """Score the due rows (or `ids`), at most `limit`, newest first, and
    store each score with VERSION and the time. A text that is not read as
    a release, or is under MIN_WORDS words, is stored with no score."""
    from django.utils import timezone
    from core.models import NewsRelease
    qs = NewsRelease.objects.filter(id__in=list(ids)) if ids is not None else NewsRelease.objects.filter(due_q())
    rows = list(qs.order_by('-release_date', '-id').values_list('id', 'company_id', 'title', 'full_text')[:limit])
    names = names_for(cid for _, cid, _, _ in rows)
    labs = labs_on_file()
    counts = {'rows': len(rows), 'scored': 0, 'not_scored': 0}
    now = timezone.now()
    for rid, cid, title, text in rows:
        score = None
        if text and _scorable(text):
            score = assay(text, title or '', names.get(cid, ()), labs).score
        counts['scored' if score is not None else 'not_scored'] += 1
        if apply:
            NewsRelease.objects.filter(id=rid).update(
                assay_score=None if score is None else round(score, 2),
                assay_version=VERSION, assay_scored_at=now)
    if apply and rows:
        bump_cutoffs()
    return counts


CUTOFF_PERCENTILES = (0.50, 0.80, 0.95)
_CUTOFF_KEY = 'adjective_assay:cutoffs:v%d:%s'
_CUTOFF_GEN = 'adjective_assay:cutoffs:gen'


def bump_cutoffs() -> None:
    from django.core.cache import cache
    try:
        cache.set(_CUTOFF_GEN, (cache.get(_CUTOFF_GEN) or 0) + 1, None)
    except Exception:  # noqa: BLE001
        pass


def cutoffs() -> Optional[Tuple[float, float, float]]:
    """The scores at the 50th, 80th and 95th percentiles of every score on
    file with this VERSION (rejected rows aside), cached until the next
    sweep writes. None while fewer than 1,000 rows are scored: a band is a
    place among peers, and a short list says little."""
    from django.core.cache import cache
    from django.db import connection
    key = _CUTOFF_KEY % (VERSION, cache.get(_CUTOFF_GEN) or 0)
    hit = cache.get(key)
    if hit is not None:
        return tuple(hit) if hit else None
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*), percentile_cont(%s) WITHIN GROUP (ORDER BY assay_score), "
            "percentile_cont(%s) WITHIN GROUP (ORDER BY assay_score), "
            "percentile_cont(%s) WITHIN GROUP (ORDER BY assay_score) "
            "FROM news_releases WHERE assay_score IS NOT NULL AND assay_version = %s "
            "AND body_status <> 'rejected'",
            [*CUTOFF_PERCENTILES, VERSION])
        n, p50, p80, p95 = cur.fetchone()
    value = (round(p50, 2), round(p80, 2), round(p95, 2)) if n and n >= 1000 else ()
    cache.set(key, list(value), 24 * 3600)
    return value or None


def band_info(score: Optional[float], cuts: Optional[Sequence[float]] = None,
              version: Optional[int] = VERSION) -> Optional[Dict]:
    """What a list row carries: the score, its band (0 to 3), the band's
    words, and `pos`, where the marker stands on a bar of four equal
    segments (0 to 1: the band's segment, and the score's place between the
    band's edges). None when there is no score, the score is another
    version's, or there are no bands yet."""
    if score is None or version != VERSION:
        return None
    cuts = cutoffs() if cuts is None else cuts
    if not cuts:
        return None
    index = band_for(score, cuts)
    edges = [0.0, *cuts, 100.0]
    lo, hi = edges[index], max(edges[index + 1], edges[index])
    # A band with no width (on file the 50th percentile is 0: most releases
    # carry no promotional word) puts its marker at the band's start.
    within = (score - lo) / (hi - lo) if hi > lo else 0.0
    pos = (index + min(1.0, max(0.0, within))) / len(BANDS)
    return {'score': round(score), 'band': index, 'label': BANDS[index][1], 'pos': round(pos, 3)}
