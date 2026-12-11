"""
Socrates and the Press Release: "The Release and the Record" (the Socrates
Personality Layer doc, section 4; built 2026-12-05).

Two columns for one release. The left holds up to three verbatim quotes from
its headline and first three paragraphs; the right holds the figures that
bear on each, from the release's own text and the platform's rows, each with
its source. No verdict, no score; the footer is fixed text.

Built by code, not by a model. The doc's rules, and where each is kept:

- "The left column is verbatim or it does not ship": a quote is a clause of
  the headline or of one of the release's first three paragraphs (the stored
  text, its boilerplate left out), found by a claim pattern (`CLAIMS`), and
  `verbatim` checks it against the stored text again when the card is built
  and when it is published.
- "The right column takes only the release's own figures and the platform's
  rows, never a model's paraphrase": every fact is a template over a row
  (`ResourceEstimate`, `EconomicStudy`, `Project.project_stage`,
  `Financing`, `FinancialDocument`) or a figure read from the release's own
  text by a pattern (`intercepts`), with its source.
- A claim the record has nothing on is not shown: a quote stands only with at
  least one fact beside it.
- Funding facts stop at the release's date: rounds before it and open on it,
  never a round after it (the doc's risk review: "fully funded" read against
  a later raise implies hypocrisy where the claim was accurate).
- Any member can open it (private); the editor publishes it, one at a time,
  and only then has it a public page and a picture (core/views/release_record.py).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

HEADER_LABEL = 'Socrates puts the release beside the record'
FOOTER = 'Quotes are verbatim. Each figure links to its page. Not advice.'
MAX_QUOTES = 3
OPENING_PARAGRAPHS = 3
PARAGRAPH_MIN_WORDS = 8
QUOTE_MAX_WORDS = 28
SITE = 'https://juniorminingintelligence.com'

# ---------------------------------------------------------------------------
# Claims: what a quote says, and which facts bear on it
# ---------------------------------------------------------------------------


@dataclass
class Claim:
    kind: str
    patterns: Tuple[re.Pattern, ...]


def _rx(*ps):
    return tuple(re.compile(p, re.I) for p in ps)


CLAIMS: Tuple[Claim, ...] = (
    Claim('results', _rx(
        r'\b(?:exceptional|outstanding|impressive|excellent|spectacular|remarkable|robust|stellar|'
        r'extraordinary|very strong|extremely high|very high)[- ]grade\b',
        r'\b(?:exceptional|outstanding|impressive|excellent|spectacular|remarkable|stellar|extraordinary)\s+'
        r'(?:\w+[- ])?(?:results?|intercepts?|intersections?|assays?|values?|drill(?:ing)?(?: results)?|'
        r'mineralization|mineralisation|widths?|grades?)\b',
        r'\bbonanza(?:[- ]grade)?\b',
        r'\bhigh[- ]grade\b',
    )),
    Claim('funding', _rx(
        r'\bfully[- ]funded\b(?!\s+(?:\S+\s+){0,8}?(?:programs?|programmes?|campaigns?|drill(?:ing)?|'
        r'exploration|budget|work|phase|season))',
        r'\bwell[- ](?:funded|financed|capitali[sz]ed)\b',
        r'\bstrong (?:treasury|balance sheet|cash position|financial position)\b',
        r'\bfunded (?:through|into|until|for (?:the )?(?:next|20\d\d))\b',
        r'\bcashed[- ]up\b',
    )),
    Claim('scale', _rx(
        r'\bworld[- ]class\b',
        r'\btier[- ](?:one|1)\b(?!["”]?\s+(?:of\b|issuer|company|listing|status|mining issuer))',
        r'\bdistrict[- ]scale\b',
        r'\b(?:large|major|significant)[- ]scale\b',
        r'\bmulti[- ]million[- ]ounce\b',
    )),
)

# A scale or results claim about a person's past work is no claim about the
# company's project: Alaska Silver's grant of options ("led by a team with a
# proven track record of large-scale mine discoveries") had Illinois Creek's
# resource beside it, and hire releases say "experience in large-scale
# exploration", "expertise in ... district-scale reinterpretation", "In that
# role he contributed to district-scale exploration programs" (2026-12-11).
# Read over the 1,111 releases of 400 days with a quote: 16 such quotes, one
# on a card; none of the 15 quotes the wider word list (team, management,
# CEO, President, appoints, board ...) also found has these words (Founders
# Metals' own name, a CEO quoted on the drilling).
PERSON_KINDS = ('scale', 'results')
PERSON_WORK = re.compile(r'\b(?:experience[ds]?|expertise|track record|career|served as|'
                         r'in (?:that|this|his|her|their) role|contributed to)\b', re.I)

# Not shown: a claim about the stage ("toward production", "shovel-ready").
# The study table is incomplete and the project's stage carries no date, so
# the record set beside such a claim was wrong as often as right in the
# replay (NexGold's Goldboro, which has a feasibility study, read "no study
# on file"; Bunker Hill, ramping up, read "PFS Completed"). Kept for when the
# table can bear it.
STAGE_CLAIM = Claim('stage', _rx(
    r'\b(?:toward|towards|path to|road to|step (?:closer )?(?:to|toward|towards)|on track (?:to|for)|'
    r'advanc\w+ (?:\w+ ){0,3}(?:to|toward|towards))\s+(?:near[- ]term |future |commercial |gold |silver |'
    r'copper )?production\b',
    r'\bnear[- ]term (?:production|producer|cash[- ]flow)\b',
    r'\bproduction decision\b',
    r'\b(?:shovel|construction)[- ]ready\b',
    r'\bfast[- ]track\w*\b',
    r'\bnext (?:\w+ )?producer\b',
    r'\bmine (?:restart|re-?start)\b',
))

# ---------------------------------------------------------------------------
# The text: headline and the first three paragraphs
# ---------------------------------------------------------------------------

_WS = re.compile(r'\s+')


def norm(s: str) -> str:
    return _WS.sub(' ', (s or '').replace(' ', ' ')).strip()


def opening_paragraphs(text: str) -> List[str]:
    """The first OPENING_PARAGRAPHS lines of the release, its boilerplate
    left out (the Adjective Assay's cleaner), a line of fewer than
    PARAGRAPH_MIN_WORDS words not counted (a dateline, a heading)."""
    return [line for line, _ in opening_lines(text)]


def opening_lines(text: str) -> List[tuple]:
    """opening_paragraphs, each with the line after it in the text ('' at
    the end): a line wrapped mid-sentence (a PDF's) goes on in a line that
    opens in lower case."""
    from .adjective_assay import clean
    lines = [ln.strip() for ln in clean(text or '').body.split('\n')]
    out = []
    for i, line in enumerate(lines):
        if len(line.split()) >= PARAGRAPH_MIN_WORDS:
            nxt = next((ln for ln in lines[i + 1:] if ln), '')
            out.append((line, nxt))
        if len(out) >= OPENING_PARAGRAPHS:
            break
    return out


_SENTENCE_SPLIT = re.compile(r'(?<=[.!?])\s+(?=[A-Z"“(])')
_CLAUSE_SPLIT = re.compile(r'(?<=[;:])\s+|\s+[–—]\s+|(?<=[.!?])\s+(?=[A-Z"“(])')


def clause_around(text: str, start: int, end: int) -> str:
    """The sentence of `text` that holds [start, end) when it has at most
    QUOTE_MAX_WORDS words; else its clause (between ; : or a dash), cut
    around the match when still longer. Verbatim: always a substring of
    `text`."""
    lo, hi = 0, len(text)
    for m in _SENTENCE_SPLIT.finditer(text):
        if m.end() <= start:
            lo = m.end()
        elif m.start() >= end:
            hi = m.start()
            break
    sentence = text[lo:hi].strip()
    if len(sentence.split()) <= QUOTE_MAX_WORDS:
        return sentence
    lo, hi = 0, len(text)
    for m in _CLAUSE_SPLIT.finditer(text):
        if m.end() <= start:
            lo = m.end()
        elif m.start() >= end:
            hi = m.start()
            break
    clause = text[lo:hi].strip(' ,;:')
    words = clause.split()
    if len(words) <= QUOTE_MAX_WORDS:
        return clause
    rel = text[lo:start].count(' ')
    a = max(0, rel - 8)
    piece = words[a:a + QUOTE_MAX_WORDS]
    return ' '.join(piece).strip(' ,;:')


_OPEN_END = re.compile(r'(?:[(\[{](?:\s*(?:the|an?))?|[“‘]|(?:(?<=[\s(\[{])|^)["\'])\s*$', re.I)


def without_open_end(quote: str) -> str:
    """The quote without a bracket or quotation mark at its end that opens
    what it leaves out: Banyan R22527's line ends 'high-grade gold (“' (a
    defined term the stored text breaks onto the next line), and the card
    printed '... gold (“…”' (drawn 2026-12-10); so with the article a
    defined term's bracket opens with ('Santa Cruz, Argentina (the “'). A
    straight quotation mark is taken off only after a space or a bracket:
    elsewhere it closes ('calls it "world-class"'). Replayed over the 1,198
    quotes of 400 days: 18 changed, each ending on such a mark."""
    prev = None
    while quote and quote != prev:
        prev = quote
        quote = _OPEN_END.sub('', quote).rstrip(' ,;:')
    return quote


def verbatim(quote: str, release) -> bool:
    """The quote is in the headline or the stored text, as written
    (whitespace aside)."""
    q = norm(quote)
    return bool(q) and (q in norm(release.title) or q in norm(release.full_text))


def _fold(text: str) -> str:
    return ' '.join((text or '').translate(_FOLD_QUOTES).split()).casefold()


_FOLD_QUOTES = str.maketrans({'’': "'", '‘': "'", '“': '"', '”': '"', '–': '-', '—': '-'})


def other_headlines(release) -> List[str]:
    """The folded headlines of the company's other shown releases."""
    from .models import NewsRelease
    if not getattr(release, 'company_id', None):
        return []
    return [_fold(t) for t in NewsRelease.objects.filter(NewsRelease.shown_q(), company_id=release.company_id)
            .exclude(pk=release.pk).values_list('title', flat=True)]


def is_other_headline(quote: str, own_title: str, others: List[str]) -> bool:
    """The quote is another release's headline, or a clause of 25 characters
    or more of one, and not the release's own: a 'Previous' / 'Next' link at
    the top of a page (West Point Gold's R15479 quoted R15480's "Drills
    32.0m of 2.01 g/t Au; Expands Defined High Grade Zone ..." beside its
    own 32.05 m of 3.51 g/t; 5 of 1,481 cards, 2026-12-11, part 3)."""
    q = _fold(quote).strip(' .…')
    return len(q) >= 25 and q not in _fold(own_title) and any(q in t for t in others)


def find_quotes(release) -> List[dict]:
    """Up to MAX_QUOTES quotes, one per kind of claim, headline first, then
    the opening paragraphs in order. No quote that is another release's
    headline (`is_other_headline`)."""
    places = [('headline', norm(release.title), None)] + [
        (f'paragraph {i + 1}', p, nxt) for i, (p, nxt) in enumerate(opening_lines(release.full_text))]
    found, kinds = [], set()
    others = None
    for where, text, next_line in places:
        for claim in CLAIMS:
            if claim.kind in kinds:
                continue
            best = None
            for rx in claim.patterns:
                m = rx.search(text)
                if m and (best is None or m.start() < best.start()):
                    best = m
            if best is None:
                continue
            quote = text if where == 'headline' and len(text.split()) <= QUOTE_MAX_WORDS else \
                clause_around(text, best.start(), best.end())
            if not verbatim(quote, release):
                continue
            quote = without_open_end(quote.strip(' ,;:'))
            if not quote:
                continue
            # A quote that begins after a ticker's bracket starts at the
            # words after it ("SICOF) is pleased to report" read badly).
            k = quote.rfind(') ', 0, max(quote.find(best.group(0)), 0))
            if 0 <= k < 60:
                quote = quote[k + 2:]
            if claim.kind in PERSON_KINDS and PERSON_WORK.search(quote):
                # About a person's past work, not the company's project: a
                # later line may still give this kind of claim.
                continue
            if where != 'headline':
                others = other_headlines(release) if others is None else others
                if is_other_headline(quote, release.title or '', others):
                    continue
            kinds.add(claim.kind)
            cut_before, cut_after = cuts(text, quote, next_line)
            found.append({'kind': claim.kind, 'quote': quote, 'where': where, 'phrase': best.group(0),
                          'cut_before': cut_before, 'cut_after': cut_after})
    return found


_ENDS_SENTENCE = '.!?"”\')'


def cuts(text: str, quote: str, next_line=None) -> tuple:
    """Whether words of the quote's sentence are left out before it and after
    it (the card prints "…" there). Inside its place, judged by the words
    around it there. At the edges of a headline (`next_line` None), nothing
    is left out: a whole headline has no full stop, and was printed with "…"
    after it. At the edges of an opening paragraph, which is a line of the
    stored text and may be a PDF's line wrapped mid-sentence: at its start by
    the quote's first character (lower case is a sentence begun earlier), at
    its end by its last character and the line after it (one that opens in
    lower case goes on with the sentence). A quote not found in its place is
    judged by its own first and last characters."""
    if not quote:
        return False, False
    # A bullet's dash opens a line whole ("– High-grade silver property ...").
    starts_whole = quote[0].isupper() or quote[0].isdigit() or quote[0] in '"“\'(-–—•'
    ends_whole = quote[-1] in _ENDS_SENTENCE
    i = text.find(quote)
    if i < 0:
        return not starts_whole, not ends_whole
    before = text[:i].rstrip()
    after = text[i + len(quote):].lstrip()
    if before:
        core = before.rstrip('"”\')')
        cut_before = not core or core[-1] not in '.!?'
    else:
        cut_before = next_line is not None and not starts_whole
    if after:
        cut_after = not ends_whole and after[0] not in '.!?'
    elif next_line is None or ends_whole:
        cut_after = False
    else:
        cut_after = quote[-1] in ',;:(“"\'-–—' or _goes_on(quote, next_line)
    return cut_before, cut_after


# A line that ends on one of these goes on in the next ("... results from
# the" / "Europa, Quintera ...").
_LINE_ENDS_MIDWAY = {'a', 'an', 'the', 'of', 'and', 'or', 'to', 'in', 'at', 'from', 'with', 'for', 'on',
                     'by', 'as', 'into', 'its', 'their', 'that', 'which'}


def _goes_on(line: str, next_line: str) -> bool:
    """The sentence at the end of `line` goes on in `next_line` (a PDF's
    wrap): the next line opens in lower case; or this one ends on a word no
    heading ends on; or both are in capitals (a headline set on two lines);
    or the next is a stray superscript ("630 km" then "2"). Measured over the
    quotes of 90 days (run 11): the subtitle lines under a headline, which
    end on a noun and are followed by the dateline, are whole."""
    if not next_line:
        return False
    words = line.split()
    return (next_line[:1].islower()
            or (bool(words) and words[-1] in _LINE_ENDS_MIDWAY)
            or (line[-30:].isupper() and next_line[:30].isupper())
            or (len(next_line) <= 3 and next_line[:1].isdigit()))


# ---------------------------------------------------------------------------
# The release's own figures: intercepts
# ---------------------------------------------------------------------------

# A thousands comma with a decimal too (2026-12-11, part 3): ATEX's "0.73%
# CuEq over 1,342.5m" and Aldebaran's "1,167.50 m of 0.48% CuEq" were read as
# nothing, their headlines' own intervals.
_N = r'(\d{1,3}(?:,\d{3})+\.\d{1,3}(?!\d)|\d{1,4}(?:[.,]\d{1,3})?)'
# "1 Metre" too (NioBay's "1.03% Nb2O5 Over 1 Metre", 2026-12-10). Feet
# since 2026-12-11: American Tungsten ("31 ft grading 0.48% WO3"), North
# Peak ("1.9 g/t Au over 135ft"), Nevada Lithium had no drill row; a feet
# length is kept as written for the row ("over 135 ft") and in metres for
# every comparison, and the metres a bracket gives are taken ("Over 74.5ft
# (22.7m)", "11.2 m (36.8 ft) grading"). Counted over the stored texts that
# day: grade over feet with metres in brackets 33, without 26, feet with
# metres before "of" or "grading" 11, without 30, metres with feet 18.
_LEN = r'\s?(?:m|metres?|meters?|ft|feet|foot)\b'
_NC = r'\d{1,4}(?:[.,]\d{1,3})?'
_OTHER_LEN = r'(?:\s*\(\s*' + _NC + _LEN + r'\s*\))?'
_FEET = re.compile(r'\s?(?:ft|feet|foot)\b', re.I)
_BRACKET_METRES = re.compile(r'\s*\(\s*(' + _NC + r')\s?(?:m|metres?|meters?)\b', re.I)
FOOT = 0.3048
# "Ag equivalent" is AgEq (Prismo's "4,311 g/t Ag equivalent over 1.35
# meters" had been read as silver, 2026-12-10).
# Tin since 2026-12-10: Eloro's "33m grading 1.39% Sn" was not read, and its
# tin quotes were set beside a lead interval. "Gold Eq" and "Ag.Eq" are the
# equivalents too (American Eagle's "275 m of 0.9 g/t Gold Eq" had been read
# as gold, Silver Storm's "516 g/t Ag.Eq" not at all).
# Since 2026-12-10 (backlog run) also the platinum group (Pt, Pd, Rh, PGE,
# PGM, the 3E / 4E sums, "Pt.eq"), gallium, germanium, tantalum, niobium,
# cesium and scandium (oxides as written): Clean Air Metals' "41.0m Grading
# 13.2 g/t Pt.eq", Stillwater's "3E" grades, Volta's "g/t Ga" and "g/t
# gallium" had no drill row, or a row of another metal. An oxide written with
# subscripts ("Ga₂O₃") is the same oxide. Not "In" (indium) or a bare "W",
# which read words ("% in").
#
# An oxide whose subscripts the stored text moved or split is the oxide too
# (2026-12-11): a PDF's text layer sets them on the line after ("77g/t Ga O
# over 117m ... \n2 3", Volta; "1.22% Li O over 53.20 m ... \n2 2", Azimut),
# an HTML <sub> comes out on a line of its own ("2.40% Li\n2\nO", PMET;
# "18.34% U\n3\nO\n8", Skyharbour; "3.63% WO\n3", Fireweed), and Li₂O, U₃O₈
# and WO₃ in unicode subscripts were missing from the list. Until then "Ga
# O" and "Ta\n2\nO\n5" read as the element (since 0daf4b97), and lithium,
# uranium and tungsten written so were not read at all: PMET's spodumene
# releases had no interval. Over the 25,567 stored texts that day: moved,
# Li 44, Ga 11, U 8, Ta 4, Nb 3, Cs 2; split, Li 235, U 227, Ta 120, Cs 55,
# WO3 66, Nb 1; unicode, U₃O₈ 45, Li₂O 36, WO₃ 31. A moved form only where
# a subscript stood between the element and the O ("Li O"; never "W O").
# Case-sensitive, though the patterns are not: "Eu O" (europium oxide in
# Volta's rare-earth tables) is no "eU O".
_OXIDE_FORMULAS = ('eU3O8', 'U3O8', 'Li2O', 'WO3', 'Ga2O3', 'Ta2O5', 'Nb2O5', 'Cs2O', 'Sc2O3')
_TO_SUBSCRIPT = str.maketrans('0123456789', '₀₁₂₃₄₅₆₇₈₉')
_LOOSE_OXIDES, _LOOSE_SYMBOLS = [], {}
for _formula in _OXIDE_FORMULAS:
    _el, _n1, _n2 = re.fullmatch(r'(e?[A-Z][a-z]?)(\d?)O(\d?)', _formula).groups()
    # Unicode subscripts, also on lines of their own ("Li\n₂\nO", Brunswick).
    _LOOSE_OXIDES.append(_el + (r'\s*' + _n1.translate(_TO_SUBSCRIPT) + r'\s*' if _n1 else '') + 'O'
                         + (r'\s*' + _n2.translate(_TO_SUBSCRIPT) if _n2 else ''))
    # Digits on lines of their own, or set apart by spaces ("Li\n2\nO").
    _LOOSE_OXIDES.append(_el + (r'\s*' + _n1 + r'\s*' if _n1 else '') + 'O' + (r'\s*' + _n2 if _n2 else ''))
    _LOOSE_SYMBOLS[_formula.upper()] = _formula
    if _n1:
        _LOOSE_OXIDES.append(_el + r'[ \t]O')
        _LOOSE_SYMBOLS[(_el + 'O').upper()] = _formula
_OXIDES = '|'.join('(?-i:' + f + ')' for f in _LOOSE_OXIDES) + r'|Ga2O3|Ta2O5|Nb2O5|Cs2O|Sc2O3'
# Lithium as the element too (2026-12-11): a clay or brine grade is "ppm Li"
# or "ppm Lithium" (Nevada Lithium's "4,154 ppm Lithium over 680 ft"), never
# Li2O, which a percentage of spodumene is; "Li" case-sensitive.
_METAL_ALT = (r'(?:' + _OXIDES + r'|Au|Ag|Cu|Zn|Pb|Ni|Mo|Sn|Li2O|U3O8|eU3O8|Sb|WO3|Co|TREO|Pt|Pd|Rh|Ga|Ge|Ta'
              r'|(?-i:Li))'
              r'(?:[\s.]?Eq(?:uivalent)?)?(?![\w₀-₉])|'
              r'(?:2PGE|PGE|PGM|3E|4E|5E)\b|'
              r'(?:gold|silver|copper)(?:[- ]eq(?:uivalent)?\b\.?)?|'
              r'zinc|lead|nickel|uranium|antimony|tungsten|tin\b|lithium oxide|lithium\b|'
              r'(?:total\s+)?rare\s+earth\s+oxides?|gallium\s+oxide|'
              r'platinum|palladium|rhodium|gallium|germanium')
_GRADE_UNIT = r'\s?(g/t|gpt|g/tonne|%|ppm)\s*(' + _METAL_ALT + r')?'
_METAL_NAMES = {'gold': 'Au', 'silver': 'Ag', 'copper': 'Cu', 'zinc': 'Zn', 'lead': 'Pb', 'nickel': 'Ni',
                'uranium': 'U3O8', 'antimony': 'Sb', 'tungsten': 'WO3', 'tin': 'Sn', 'lithium oxide': 'Li2O',
                'lithium': 'Li',
                'gold-equivalent': 'AuEq', 'gold equivalent': 'AuEq', 'silver-equivalent': 'AgEq',
                'silver equivalent': 'AgEq', 'copper-equivalent': 'CuEq', 'copper equivalent': 'CuEq',
                'platinum': 'Pt', 'palladium': 'Pd', 'rhodium': 'Rh', 'gallium': 'Ga', 'germanium': 'Ge',
                # Volta's "0.81% Total Rare Earth Oxide and 68.13 g/t Gallium
                # Oxide over 688 m" (its headline had read as gallium).
                'gallium oxide': 'Ga2O3', 'rare earth oxide': 'TREO', 'rare earth oxides': 'TREO',
                'total rare earth oxide': 'TREO', 'total rare earth oxides': 'TREO'}
_SYMBOLS = {'EU3O8': 'eU3O8', 'U3O8': 'U3O8', 'LI2O': 'Li2O', 'TREO': 'TREO', 'WO3': 'WO3',
            'GA2O3': 'Ga2O3', 'TA2O5': 'Ta2O5', 'NB2O5': 'Nb2O5', 'CS2O': 'Cs2O', 'SC2O3': 'Sc2O3',
            'PGE': 'PGE', '2PGE': '2PGE', 'PGM': 'PGM', '3E': '3E', '4E': '4E', '5E': '5E'}
_SUBSCRIPTS = str.maketrans('₀₁₂₃₄₅₆₇₈₉', '0123456789')


def _metal(raw: str) -> str:
    raw = (raw or '').strip().translate(_SUBSCRIPTS)
    if not raw:
        return ''
    low = ' '.join(raw.lower().split())
    if low in _METAL_NAMES:
        return _METAL_NAMES[low]
    squeezed = re.sub(r'\s+', '', raw).upper()
    if squeezed in _LOOSE_SYMBOLS:
        return _LOOSE_SYMBOLS[squeezed]
    word = re.match(r'(gold|silver|copper)[- ]eq(?:uivalent)?\.?$', low)
    if word:
        return _METAL_NAMES[word.group(1)] + 'Eq'
    m = re.match(r'(?i)(eU3O8|U3O8|Li2O|TREO|WO3|Ga2O3|Ta2O5|Nb2O5|Cs2O|Sc2O3|2PGE|PGE|PGM|[345]E|[A-Z][a-z]?)'
                 r'[\s.]?(eq(?:uivalent)?)?$', raw)
    if not m:
        return raw
    sym = _SYMBOLS.get(m.group(1).upper(), m.group(1)[0].upper() + m.group(1)[1:].lower())
    return sym + ('Eq' if m.group(2) else '')


# A grade with its metal inside the unit: Westward Gold's "13.4 Metres of
# 6.55 g Au/t", Eloro's "202.43g Ag eq/t (69.80g Ag/t, ...)", Vista Gold's
# "4g Au/t" (33 releases on 2026-12-10, 17 of them with no drill row). Read
# as "g/t Au", the text rewritten to the same length so every place in it
# stays where it was.
_UNIT_HOLDS_METAL = re.compile(r'(?<![A-Za-z])g(\s?)(Au|Ag|Pt|Pd)((?:[\s.]?eq(?:uivalent)?)?)(\s?)/(\s?)t\b', re.I)


def _metal_out_of_unit(text: str) -> str:
    def swap(m):
        out = 'g/t' + m.group(2) + (' ' + m.group(3).lstrip(' .') if m.group(3) else '')
        return out + ' ' * (len(m.group()) - len(out)) if len(out) <= len(m.group()) else m.group()
    return _UNIT_HOLDS_METAL.sub(swap, text)
_LEN_THEN_GRADE = re.compile(_N + _LEN + _OTHER_LEN + r'\s+(?:of|grading|at|@|averaging)\s+' + _N + _GRADE_UNIT,
                             re.I)
# A bracket may close on the next line: Apex's "0.309% W (0.389% WO\n3\n) over
# 0.98 m" (2026-12-11; tungsten written "W" alone stays unread).
_GRADE_THEN_LEN = re.compile(_N + _GRADE_UNIT + r'\s*\)?\s+(?:\w+\s+){0,2}?(?:over|across)\s+' + _N + _LEN, re.I)
# A length after "at", "from", "to" or "depth of" is a depth ("a photo of
# KLM26-030 at 361 m grading 121.75 g/t Au"), not the interval's width.
_DEPTH_BEFORE = re.compile(r'(?:\bat|\bfrom|\bto|\bdepth of|\bbelow|\bdownhole)\s*$', re.I)
# A run of grades, each naming its metal, shares one width: "1.36% Cu and
# 3.10 g/t Ag over 36.30m" (Metals Creek), "126 m at 0.46% Cu, 0.53 g/t Au,
# 2.14 g/t Ag". The two patterns above bind the width to one end of the run
# only, so a copper release read as silver (2026-12-10, "Drill results on
# file"). Not where the run's first grade belongs to a width of its own
# ("10 m of 2% Cu and 1 g/t Au over 5 m"): two intervals, as written.
_ITEM = _N + r'\s?(g/t|gpt|g/tonne|%|ppm)\s*(' + _METAL_ALT + r')'
# "+" and "with" join a run too: Metals Creek's "14% Copper + 216 g/t Silver
# over 0.55m", Silver One's "3,800 g/t silver with 0.97% copper over 0.35 m".
_SEP = r'(?:\s*,\s*(?:and\s+)?|\s*\+\s*|\s+(?:and|plus|with|&)\s+)'
_ITEM_RX = re.compile(_ITEM, re.I)
_LIST_BEFORE = re.compile(r'(?<![\w.,])(?:' + _ITEM + _SEP + r')+$', re.I)
_LIST_AFTER = re.compile(r'(?:' + _SEP + _ITEM + r')+', re.I)
_WIDTH_OF_BEFORE = re.compile(_N + _LEN + _OTHER_LEN + r'\s+(?:of|grading|at|@|averaging)\s+$', re.I)
_OVER_AFTER = re.compile(r'\s*\)?\s+(?:\w+\s+){0,2}?(?:over|across)\s+' + _N + _LEN, re.I)
# A grade after ">" or "<" is a threshold, and a length "of strike" no width:
# Southern Cross's "seven >100 g/t Au intervals and 20 >15 g/t Au over 400 m
# of strike" had been its drill row, "15 g/t Au over 400 m" (2026-12-10).
_THRESHOLD_BEFORE = re.compile(r'[<>≤≥]\s*$')
# An equivalent grade before a bracket of its components shares the
# bracket's width, and so does a grade before "(plus ...)": Eloro's "202.43g
# Ag eq/t (69.80g Ag/t, 1.21% Zn ...) over 325.48 m" had given the width to
# the components alone, and Volta's "81g/t Ga O (plus 1.4% TREO) over
# 131.9m" to the TREO (2026-12-11, part 3). The grades inside then follow
# it. Not a metal before a bracketed equivalent ("3.44% Cu, 1.80 g/t Au, and
# 25.5 g/t Ag (4.86% CuEq) over 3.3 m", Selkirk): the run before the bracket
# would need the width, and the silver alone took it in the trial. The lead
# stands right before the bracket's "(", a quoted abbreviation allowed
# between (ATEX's "0.80% Copper Equivalent “CuEq” (0.50% Cu, ...) over 1,010
# metres"), whatever the bracket holds (its "0.46% Cu 0.31 g/t Au" has no
# comma); never a number glued to a digit or a point (Troilus's "0 .85 g/t
# AuEq (...)" is no 85 g/t).
_BRACKET_LEAD = re.compile(r'(?<![\d.,])' + _ITEM + r'(?:\s*[“"][^“”"]{1,12}[”"])?\s*$', re.I)
# The other way round: metals before a bracketed equivalent share its width,
# the run's first grade leading and the equivalent following ("3.44% Cu,
# 1.80 g/t Au, and 25.5 g/t Ag (4.86% CuEq) over 3.3 m", Selkirk; until
# 2026-12-11 only the CuEq was read).
_RUN_BEFORE_PAREN = re.compile(r'(?<![\w.,])(?:' + _ITEM + _SEP + r')*' + _ITEM + r'\s*$', re.I)
_BRACKET_CLOSE = re.compile(r'\s*\)')
_BRACKET_PLUS = re.compile(r'\(\s*plus\s', re.I)
_WIDTH_WORD = re.compile(r'\b(?:over|across)\b', re.I)
_STRIKE_AFTER = re.compile(r'\s+(?:of\s+)?(?:strike|along\s+strike)\b', re.I)


def _num(s: str) -> Optional[float]:
    try:
        return float(s.replace(',', '.') if s.count(',') == 1 and '.' not in s and len(s.split(',')[1]) <= 2
                     else s.replace(',', ''))
    except (TypeError, ValueError):
        return None


def _width(text: str, length_s: str, at: int) -> Tuple[Optional[float], Optional[float], str]:
    """(metres, as written, 'm' or 'ft') of the length `length_s` that ends
    at `at`: a length in feet is the metres a bracket after it gives, else
    converted."""
    length = _num(length_s)
    feet = _FEET.match(text, at)
    if length is None or not feet:
        return length, length, 'm'
    other = _BRACKET_METRES.match(text, feet.end())
    if other and _num(other.group(1)):
        return _num(other.group(1)), _num(other.group(1)), 'm'
    return round(length * FOOT, 3), length, 'ft'


def intercepts(text: str) -> List[dict]:
    """Length-and-grade pairs the release states ("14.0 m of 0.62 g/t Au",
    "0.62 g/t Au over 14 m"), as written, in the order the text states them;
    `start` is each grade's place in the text. A run of grades with their
    metals shares its width (`_LIST_BEFORE`); every grade of a run but its
    first `follows` (a copper release writes "0.46% Cu, 0.53 g/t Au, 2.14 g/t
    Ag", and counted alike the gold and silver of each run outnumbered its
    copper: `stated_most`)."""
    text = _metal_out_of_unit(text or '')
    out = []

    def add(length_s, len_end, grade_s, unit, metal, start, end, follows=False):
        (length, written, length_unit), grade = _width(text, length_s, len_end), _num(grade_s)
        if length and grade:
            out.append({'length': length, 'grade': grade, 'unit': unit.lower().replace('gpt', 'g/t'),
                        'metal': _metal(metal or ''), 'text': norm(text[start:end]), 'start': start,
                        'follows': follows, 'written_length': written, 'length_unit': length_unit})

    for m in _LEN_THEN_GRADE.finditer(text):
        if _DEPTH_BEFORE.search(text[max(0, m.start() - 14):m.start()]):
            continue
        add(m.group(1), m.end(1), m.group(2), m.group(3), m.group(4), m.start(), m.end())
        tail = _LIST_AFTER.match(text, m.end()) if m.group(4) else None
        if tail and not _OVER_AFTER.match(text, tail.end()):
            for it in _ITEM_RX.finditer(text, tail.start(), tail.end()):
                add(m.group(1), m.end(1), it.group(1), it.group(2), it.group(3), it.start(), it.end(), follows=True)
    for m in _GRADE_THEN_LEN.finditer(text):
        if _THRESHOLD_BEFORE.search(text[max(0, m.start() - 3):m.start()]) or _STRIKE_AFTER.match(text, m.end()):
            continue
        head = _LIST_BEFORE.search(text, max(0, m.start() - 240), m.start()) if m.group(3) else None
        run = bool(head) and not _WIDTH_OF_BEFORE.search(text, max(0, head.start() - 40), head.start())
        lead = metals = None
        if _BRACKET_CLOSE.match(text, m.end(3) if m.group(3) else m.end(2)):
            paren = text.rfind('(', max(0, m.start() - 240), m.start())
            if paren != -1 and ')' not in text[paren:m.start()] and not _WIDTH_WORD.search(text, paren, m.start()):
                lead = _BRACKET_LEAD.search(text, max(0, paren - 120), paren)
                if not (lead and (_BRACKET_PLUS.match(text, paren) or _metal(lead.group(3)).endswith('Eq'))
                        and not _WIDTH_OF_BEFORE.search(text, max(0, lead.start() - 40), lead.start())):
                    lead = None
                if (lead is None and m.group(3) and _metal(m.group(3)).endswith('Eq')
                        and not text[paren + 1:m.start()].strip()):
                    metals = _RUN_BEFORE_PAREN.search(text, max(0, paren - 240), paren)
                    if metals and (any(_metal(it.group(3)).endswith('Eq')
                                       for it in _ITEM_RX.finditer(text, metals.start(), metals.end()))
                                   or _WIDTH_OF_BEFORE.search(text, max(0, metals.start() - 40), metals.start())):
                        metals = None
        if lead:
            add(m.group(4), m.end(4), lead.group(1), lead.group(2), lead.group(3), lead.start(), m.end())
        if metals:
            for k, it in enumerate(_ITEM_RX.finditer(text, metals.start(), metals.end())):
                add(m.group(4), m.end(4), it.group(1), it.group(2), it.group(3), it.start(), m.end(), follows=k > 0)
            lead = metals
        if run:
            for k, it in enumerate(_ITEM_RX.finditer(text, head.start(), head.end())):
                add(m.group(4), m.end(4), it.group(1), it.group(2), it.group(3), it.start(), m.end(),
                    follows=k > 0 or bool(lead))
        add(m.group(4), m.end(4), m.group(1), m.group(2), m.group(3), m.start(), m.end(), follows=run or bool(lead))
    out.sort(key=lambda i: i['start'])
    # Implausible pairs are the pattern's misreadings: a hole length, a
    # percentage of something else.
    # A percentage needs its metal: "10.99 % over 14 m" says nothing a
    # reader can check.
    return [i for i in out if 0 < i['length'] <= 1500 and (i['unit'] != '%' or (i['grade'] <= 60 and i['metal']))]


def stated_most(intervals: List[dict]) -> Dict[Tuple[str, str], Tuple[int, int]]:
    """Per unit and metal, how often the text leads with it and how often it
    states it at all: compared in that order, the gold and silver that follow
    a copper grade in each run do not outnumber the copper (Panoro's
    Cotabambas read as silver, 2026-12-10)."""
    out: Dict[Tuple[str, str], Tuple[int, int]] = {}
    for i in intervals:
        lead, total = out.get((i['unit'], i['metal']), (0, 0))
        out[(i['unit'], i['metal'])] = (lead + (0 if i.get('follows') else 1), total + 1)
    return out


def _g(x: float) -> str:
    return f'{x:,.2f}'.rstrip('0').rstrip('.') if x < 100 else f'{x:,.0f}'


# ---------------------------------------------------------------------------
# Facts from the rows
# ---------------------------------------------------------------------------

def _fact(text: str, label: str, url: str = '') -> dict:
    return {'text': text, 'source': label, 'url': url}


def _company_url(company_id: int) -> str:
    return f'/companies/{company_id}'


def results_facts(release, quote: str = '') -> List[dict]:
    """The release's own intervals (`drill_results.new_intervals`: none the
    text calls historical or a surface sample, none it contradicts, none an
    earlier release of the company stated), of the unit and metal
    `drill_results.claim_group` chooses for the quote, the profile's "Drill
    results on file" rule, so that card and row give one figure for a release
    unless the quote is about another metal. The highest grade among them and
    the highest grade times width (both, or a long low-grade interval stands
    alone beside "high-grade": Arizona Gold's 12.65 m at 5.22 g/t sat behind
    101 m at 1.2 g/t); then the resource on file for the project the release
    is about.

    Until 2026-12-10 the card took gold whenever the quote named it, wherever
    (Gladiator's "High-Grade Copper-Gold" release was set beside 0.69 g/t Au),
    counted the company's own name ("Kuya Silver"), and set an earlier
    release's hole beside the claim (ATEX's 852 m of 0.82% CuEq in five
    releases after the one that reported it). No card had been opened or
    published then (no `ReleaseRecord` row).

    The intervals only when Jev reads the release as reporting the company's
    own results (`drill_results.results_gate`, the drill rows' gate; the
    owner's choice, 2026-12-10): a commencement (Northstar's "Commences
    Drilling at Historic High-Grade Cam Copper Mine", 23.1% Cu over 1.4 m), a
    budget or an acquisition quotes intervals no earlier release on file
    stated."""
    from . import drill_results as dr
    out = []
    if dr.results_gate(release):
        return resource_facts(release, grade_only=True)
    fresh = dr.new_intervals(release)
    group = dr.claim_group(fresh, quote, release.title or '', dr.name_forms(release.company))
    same = [i for i in fresh if (i['unit'], i['metal']) == group] if group else []
    if same:
        top = max(same, key=lambda i: (i['grade'], i['length']))
        wide = max(same, key=lambda i: i['grade'] * i['length'])
        n = len(same)
        out.append(_fact('Highest grade stated, historical and previously released intervals left out: '
                         f'{dr.interval_text(top)}.', "the release's own text", release.url or ''))
        if wide is not top:
            out.append(_fact(f'Highest grade times width among them: {dr.interval_text(wide)} '
                             f'({n} {"interval" if n == 1 else "intervals"} of {group[1]}).',
                             "the release's own text", release.url or ''))
    out.extend(resource_facts(release, grade_only=True))
    return out


_METAL_FIELDS = {
    'gold': ('gold_grade_gpt', 'gold_ounces', 'g/t Au', 'oz Au'),
    'silver': ('silver_grade_gpt', 'silver_ounces', 'g/t Ag', 'oz Ag'),
    'copper': ('copper_grade_pct', None, '% Cu', None),
}
_MI = ('measured', 'indicated', 'measured_indicated', 'mi', 'm&i')


def _project_resources(project):
    """The project's latest report vintage: {'mi': (tonnes, rows), 'inferred': (...)}."""
    rows = list(project.resources.all())
    if not rows:
        return None, None
    latest = max(r.report_date for r in rows)
    rows = [r for r in rows if r.report_date == latest]
    return latest, rows


def _project_words(name: str) -> str:
    return re.sub(r'\s*\(.*?\)\s*', ' ', name or '').replace(' Project', '').replace(' Property', '').strip()


def release_projects(release, fallback_flagship: bool):
    """The projects the release is about: its own project, else those whose
    name its headline or opening paragraphs state, else (when asked) the
    flagship. OceanaGold's Wharekirauponga release had been set beside the
    resource of Haile, another project."""
    from .models import Project
    projects = list(Project.objects.filter(company_id=release.company_id, is_active=True)
                    .prefetch_related('resources').order_by('-is_flagship', 'id'))
    if release.project_id:
        own = [p for p in projects if p.id == release.project_id]
        if own:
            return own
    text = norm(release.title) + ' ' + ' '.join(opening_paragraphs(release.full_text))
    named = [p for p in projects if len(_project_words(p.name)) >= 4
             and re.search(r'(?<!\w)' + re.escape(_project_words(p.name)) + r'(?!\w)', text, re.I)]
    if named:
        return named
    return [p for p in projects if p.is_flagship][:1] if fallback_flagship else []


def resource_facts(release, grade_only: bool = False) -> List[dict]:
    """The resource on file for the projects the release is about (latest
    report each, at most two), M&I and Inferred apart."""
    out = []
    projects = release_projects(release, fallback_flagship=not grade_only)
    for p in projects:
        latest, rows = _project_resources(p)
        if not rows:
            continue
        metal = p.primary_commodity if p.primary_commodity in _METAL_FIELDS else 'gold'
        gfield, ofield, gunit, ounit = _METAL_FIELDS[metal]
        parts = []
        for label, cats in (('M&I', _MI), ('Inferred', ('inferred',))):
            sel = [r for r in rows if (r.category or '').lower() in cats]
            tonnes = sum(float(r.tonnes or 0) for r in sel)
            graded = [(float(getattr(r, gfield)), float(r.tonnes or 0)) for r in sel if getattr(r, gfield)]
            if not tonnes or not graded:
                continue
            grade = sum(g * t for g, t in graded) / (sum(t for _, t in graded) or 1)
            text = f'{label} {tonnes / 1e6:,.1f} Mt at {_g(grade)} {gunit}'
            if not grade_only and ofield:
                oz = sum(float(getattr(r, ofield) or 0) for r in sel)
                if oz:
                    text += f' ({oz:,.0f} {ounit})'
            parts.append(text)
        if parts:
            url = next((r.report_url for r in rows if r.report_url), '') or _company_url(release.company_id)
            out.append(_fact(f'Resource on file, {p.name} ({latest:%b %Y}): ' + '; '.join(parts) + '.',
                             'the resource estimate on file', url))
        if len(out) >= 2:
            break
    # Nothing is said of a resource not on file: the table's coverage, not
    # the company's work, would be speaking.
    return out


def stage_facts(release) -> List[dict]:
    """The studies on file before the release, by type and date. Not the
    project's stage: the field carries no date and lags (Bunker Hill, in
    production ramp-up, read "PFS Completed")."""
    from .models import EconomicStudy
    out = []
    projects = release_projects(release, fallback_flagship=True)
    rows = list(EconomicStudy.objects.filter(project__in=projects, release_date__lte=release.release_date)
                .select_related('project').order_by('-release_date'))
    seen = []
    for s in rows:
        # The same study entered twice (Bunker Hill's 2022 PFS, a month apart).
        if any(t.project_id == s.project_id and t.study_type == s.study_type
               and abs((t.release_date - s.release_date).days) <= 90 for t in seen):
            continue
        seen.append(s)
        out.append(_fact(f'{s.get_study_type_display()} on file, {s.project.name}: {s.release_date:%b %d, %Y}.',
                         'the study on file', _company_url(release.company_id)))
        if len(out) >= 2:
            break
    return out


def _money(x) -> str:
    x = float(x or 0)
    return f'C${x / 1e6:,.1f}M' if x >= 1e6 else f'C${x / 1e3:,.0f}K'


def funding_facts(release) -> List[dict]:
    """Equity rounds closed in the 12 months to the release and open on its
    date; the latest MD&A on file before it. Nothing after the release."""
    from .models import FinancialDocument, Financing
    day = release.release_date
    out = []
    eq = Financing.objects.filter(company_id=release.company_id, is_deleted=False,
                                  financing_type__in=Financing.EQUITY_TYPES)
    closed = list(eq.filter(status='closed', closing_date__gt=day - timedelta(days=365), closing_date__lte=day)
                  .order_by('-closing_date'))
    if closed:
        last = closed[0]
        total = sum(float(f.amount_raised_usd or 0) for f in closed)
        out.append(_fact(
            f'Equity rounds closed in the 12 months to the release: {len(closed)}, {_money(total)} in all; '
            f'the last {_money(last.amount_raised_usd)} on {last.closing_date:%b %d, %Y}.',
            'the financings on file', f'/companies/{release.company_id}/financing'))
    open_rounds = list(eq.filter(announced_date__lte=day).exclude(status__in=('closed', 'cancelled'))
                       .exclude(closing_date__lt=day - timedelta(days=60)))
    for f in open_rounds[:2]:
        out.append(_fact(f'Open on the release date: {_money(f.amount_raised_usd)} announced '
                         f'{f.announced_date:%b %d, %Y}.', 'the financings on file',
                         f'/companies/{release.company_id}/financing'))
    mda = (FinancialDocument.objects.filter(company_id=release.company_id,
                                            doc_kind__in=('annual_mda', 'interim_mda', 'mda'),
                                            period_end__lte=day)
           .order_by('-period_end').first())
    # Only a recent one: an older MD&A on file says more about the hunt's
    # coverage than about the company (a 2024 MD&A beside a 2026 release).
    if mda is not None and (day - mda.period_end).days <= 270:
        out.append(_fact(f'Latest MD&A on file before the release: period ended {mda.period_end:%b %d, %Y}.',
                         'the filing on file', getattr(mda, 'source_url', '') or
                         f'/companies/{release.company_id}'))
    return out


def scale_facts(release) -> List[dict]:
    return resource_facts(release, grade_only=False)


FACTS = {'results': results_facts, 'funding': funding_facts, 'scale': scale_facts}


# ---------------------------------------------------------------------------
# The card
# ---------------------------------------------------------------------------

_OUNCES = re.compile(r' \([\d,]+ [^)]*\)')


def merged_facts(first: List[dict], more: List[dict]) -> List[dict]:
    """`first`, then each fact of `more` it does not hold; a figure that
    adds only ounces to one already there takes its place (a scale claim's
    resource line beside a results claim's, of the same project)."""
    out = list(first)
    for f in more:
        key = _OUNCES.sub('', f['text'])
        at = next((k for k, g in enumerate(out) if _OUNCES.sub('', g['text']) == key), None)
        if at is None:
            out.append(f)
        elif len(f['text']) > len(out[at]['text']):
            out[at] = f
    return out


def build(release) -> Optional[dict]:
    """The card for `release`, or None when no quote has a fact beside it.
    A quote that holds two kinds of claim is one pair with the facts of both
    (2026-12-11): Epic Gold's "Expands High-Grade Gold Corridor, Advances
    District-Scale Hawkins ..." and Equinox's Musselwhite and Valentine line
    stood twice, each time beside the same resource, in the card and the
    picture (2 of the 581 cards of 400 days)."""
    pairs = []
    for q in find_quotes(release):
        facts = results_facts(release, q['quote']) if q['kind'] == 'results' else FACTS[q['kind']](release)
        if not facts:
            continue
        same = next((p for p in pairs if norm(p['quote']) == norm(q['quote'])), None)
        if same is not None:
            same['facts'] = merged_facts(same['facts'], facts)[:3]
            continue
        pairs.append({**q, 'facts': facts[:3]})
        if len(pairs) >= MAX_QUOTES:
            break
    if not pairs:
        return None
    company = release.company
    return {
        'label': HEADER_LABEL,
        'release': {'id': release.id, 'title': norm(release.title), 'date': release.release_date.isoformat(),
                    'url': release.url or ''},
        'company': {'id': company.id, 'name': company.name, 'ticker': company.ticker_symbol or '',
                    'exchange': (company.exchange or '').upper()},
        'pairs': pairs,
        'footer': FOOTER,
    }


def card_hash(card: Optional[dict]) -> str:
    return hashlib.sha256(json.dumps(card, sort_keys=True, default=str).encode()).hexdigest() if card else ''


def still_verbatim(card: dict, release) -> List[str]:
    """Quotes no longer in the stored text (the text was read again since)."""
    return [p['quote'] for p in (card or {}).get('pairs') or [] if not verbatim(p['quote'], release)]
