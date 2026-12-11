"""
"Drill results on file": a section of the company profile (the SEO plan of
2026-12-09, a 90+ day build: "[company] drill results: No page. A profile
section ... A section, not a new URL"; built 2026-12-10).

The company's releases of the last four years that report drill results,
newest first, each with the interval of the highest grade times width the
release itself states. Every word the section prints is made here; the page
only draws it (`section`).

Which releases count (`reason`), each rule measured by a read-only replay
over every active company's shown releases on 2026-12-10
(`c:/tmp/decisions/seo_plan_2026_12_09/drill10/`):

- Jev's reading of the headline, not a headline pattern: typed drill_results
  with `jev_reports_result` at the materiality threshold (0.50, settings.JEV)
  or above. A plan, a commencement or a program expansion scores low, a
  quarterly report is typed corporate, an acquisition is typed acquisition;
  those releases quote earlier or historical intervals (1,255 plans with an
  interval in the text). A headline pattern kept 2,713 rows against Jev's
  3,066, and its 67 rows Jev did not keep were mostly acquisitions quoting a
  property's historical drilling. A release Jev has not read waits for the
  nightly catch-up.
- A headline about surface work (trench, channel, grab, chip, soil, sampling,
  mapping, prospecting, "on surface") with no word of drilling is not drill
  results (417 releases); nor a survey's (geophysics, magnetics, airborne,
  geochemistry) unless it also names drilling or states a grade (171); nor a
  release whose text never names drilling (46).
- The interval: of the intervals the text states (`release_record.intercepts`:
  length and grade as written, either order, depths skipped, a run of grades
  sharing one width, a threshold grade or a strike length no interval), those
  of one unit and metal (`lead_group`): the headline's first interval that
  names its metal (of its run, the metal the headline names first); else the
  metal the headline names, by word or symbol, the company's own name taken
  out ("Athena Gold Drills 1.02 Gold Over 51.8 Meters"); else the unit and
  metal stated most, a run counted by the grade it leads with
  (`release_record.stated_most`). The highest grade times width among them
  (gram-metres or %-metres). A headline metal the text gives no interval of
  means no row (67: Metals Creek's Ogden gold release gave copper and silver
  only), unless the headline names a later metal the text gives and the
  text states no grade without its metal (A2 Gold's "Antimony-Gold").
  The Release and the Record sets the same choice beside a claim
  (`claim_group`).
- Left out of the choice: an interval an earlier release of the company
  already stated (same grade, unit, metal and length; later releases restate
  old ones, Onyx's 69.6 m of 3.4 g/t Au in R17134 and R13616; 216 releases
  had nothing else); one a sentence that states it calls historical,
  previously released or a surface sample (`HISTORICAL`, `SURFACE_SAMPLE`;
  Faraday's R28489, Galway's R12219, Red Pine's channel sample); one the
  text also gives under another metal (`contradicted`: Argenta's "553 g/t
  Ag" and "553 g/t Au" over 1.0 m).
- Changed 2026-12-10 evening, with The Release and the Record's card moved
  onto this choice: a run is counted by the grade it leads with, tin is read,
  "Ni-Cu" is nickel, "Gold Eq" and "Ag.Eq" are equivalents, "+" and "with"
  join a run, a threshold grade (">15 g/t") and a strike length are no
  interval, a headline interval with no metal is passed over for the metal
  the headline names. Replayed over every active company in five passes
  (`c:/tmp/decisions/seo_plan_2026_12_09/reader11/`, every changed row and
  card read): rows 3,039 to 3,085, 127 changed; card and row give the same
  figure for 1,003 of the 1,018 releases with both (340 differed before),
  the 15 others a quote about another metal or a sampling release's samples.
- The interval names its metal or the release has no row: "171 g/t" over
  9 m was germanium, "13.2 g/t" platinum equivalent (73 releases). Taking
  another metal's interval instead went wrong (NevGold's "1.06 G/T Oxide Au"
  fell to an antimony interval).
- Changed 2026-12-10 (backlog run), each counted over every active company
  first (`c:/tmp/decisions/backlog_run_2026_12_10/`): the reader takes a
  metal inside its unit ("6.55 g Au/t", "g Ag eq/t"), the platinum group
  ("g/t Pt.eq", "3E", "PGE"), gallium, germanium, tantalum, niobium, cesium
  and scandium (oxides as written) and a singular "metre"; a grade with no
  metal is given the release's metal when the release names one element and
  no equivalent (`sole_metal`; earlier texts are compared as written,
  `stated_before`, or a "Next" link's bare grade hid Revival's headline
  interval), or the metal the text states it with when the headline gives
  it bare (Fortune Bay); a release Jev reads as another company's news has
  no row (`another_company`), nor one whose headline calls its results
  historical with no new drilling before it (`historical_headline`); a list
  goes on in the sentence that introduced it across a line break (Honey
  Badger).
- Changed 2026-12-11 (part 3): the headline of a later release of the
  company is blanked out of a text before its intervals are read
  (`without_later_headlines`): a "Next" link or a recent-news sidebar
  rendered when the text was fetched had made the later release's own
  headline interval "stated before" (828 such headlines in 704 texts).
  Replayed over every active company (`c:/tmp/decisions/
  backlog_run_2026_12_11_p3/`): rows 3,233 to 3,251, 156 changed, nearly all
  now the release's own headline interval. A tie in `stated_most` goes to
  the group that names its metal.
- Changed later on 2026-12-11 (part 3), each counted before it was built
  (`rule_counts.py`, `bracket_count.py` there): an equivalent grade before a
  bracket of its components takes the bracket's width (`release_record.
  _BRACKET_LEAD`; 216 texts changed, none lost an interval), a number with
  a thousands comma and a decimal is read whole ("1,342.5 m" had been 342.5),
  a lead-in that dates the result to an earlier release is historical (three
  rows), a metal word before "Mine" is a name (one row), a trench or channel
  headline whose only drill words are intersects / intercepts is surface
  work and the company's own name is no surface word (fifteen rows). Rows
  3,251 to 3,247, 61 changed, every one read.
- Not named: the hole. A hole id stood before the interval in a quarter of
  rows, and was often the previous interval's hole.
- Not caught, read in the samples: an earlier hole quoted without the word
  "historical" (Emperor's 2006 holes), a neighbour's hole cited for
  comparison, a typo the text does not contradict.

Four years, not two: 119 companies had fewer than three rows in 24 months
and 60 of them gain rows over 48; Jev has read every release of the four
years. Twelve rows at most. On 2026-12-10: 316 of 416 active companies with a
row, 232 with three or more, 95 with twelve; 3,039 rows; 60 to 150 ms a
company (2 s at most, Southern Cross Gold's long texts), cached a day.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta
from typing import Iterable, List, Optional, Tuple

from .release_record import intercepts, stated_most

WINDOW_DAYS = 1461  # four years
MAX_ROWS = 12
HEADING = 'Drill results on file'
GUIDE_URL = '/guides/how-to-interpret-mining-drill-results'

DRILL_WORD = re.compile(r'\b(?:drill\w*|holes?|core|DDH|RC|diamond|intercept\w*|intersect\w*)\b', re.I)
SURFACE_WORD = re.compile(r'\b(?:trench\w*|channels?|grab|chip|soil|outcrop|boulder|prospecting|mapping|'
                          r'sampl\w*|till|surface (?:exploration|work|results|program\w*)|(?:on|at) surface)\b',
                          re.I)
SURVEY_WORD = re.compile(r'(?i:\b(?:geophysic\w*|surveys?|magnetic\w*|magnetometr\w*|airborne|lidar|geochemi\w*|'
                         r'gravity|radiometric|hyperspectral|drone)\b)|\bIP\b')
GRADE_IN_HEADLINE = re.compile(r'\d\s?(?:g/t|gpt|%|ppm)', re.I)
# A trench or channel headline whose only drill words are "intersects" or
# "intercepts" reports surface work (Kobo's "High-Grade Gold Intersections in
# Trenching", Coppernico's "Channel Samples Intersect"; 2026-12-11, part 3).
# Not a lone "Channel": Inventus's "New Gold-Bearing Channel with Thickest
# Intercept" is a drill hole in a conglomerate channel.
TRENCH_WORK = re.compile(r'\b(?:trench\w*|channels|channel\s+sampl\w*)\b', re.I)
CORE_DRILL_WORD = re.compile(r'\b(?:drill\w*|holes?|core|DDH|RC|diamond)\b', re.I)
TEXT_DRILL = re.compile(r'\b(?:drill\w*|DDH|core)\b', re.I)
# An interval its own sentence calls historical is older work quoted for
# context (Faraday's R28489 set a historical hole's 15.24 m of 0.25% copper
# beside its new hole), not the release's result. The word must qualify the
# work, not a name: "Next to Historic Chicago Mine, 56.4 g/t Au over 1.5m"
# is North Peak's own hole.
# Likewise an interval "previously released" (Galway's R12219 set "previously
# released high-grade intercepts of 44.1 g/t gold over 9.5 metres" beside its
# new hole; "the previously reported zone" is not the interval), and a surface
# sample's (Red Pine's "A 2017 channel sample from the Root Vein grading
# 88.50 g/t gold over 1.00 m").
_OLD_WORK = (r'(?:drill\w*|holes?|intercepts?|intersections?|results?|assays?|trench\w*|channel\w*|chip|'
             r'sampl\w*|intervals?|operators?|data|work|values?|grades?|core|maps?|records?|reports?|exploration)')
# "Historically" only of old work: "historically mined F Vein" (Kootenay) and
# "the historically defined South Zone" (American Eagle) are places, and their
# sentences give new intervals; Trident's "encountered historically in
# drilling, with previous operators reporting 633.61 g/t Au" is old work
# (2026-12-10).
OLD_HISTORIC = re.compile(
    r'\bhistoric(?:al)?\s+(?:[\w-]+\s+){0,2}?' + _OLD_WORK + r'\b|'
    r'\bhistorically\s+(?:(?:reported|recorded|drilled|returned|intersected|sampled|assayed)\b|'
    r'(?:[\w-]+\s+){0,3}?' + _OLD_WORK + r'\b)|'
    r'\bprevious (?:operators?|owners?)\b', re.I)
# And a lead-in that dates the result to an earlier release (2026-12-11,
# part 3): Dynasty's year-end review quotes "discovery holes reported in
# January, 2023", Laurion "Its best intercept was reported on May 14, 2014",
# NorthIsle "hole NW24-29 (see news release dated November 5, 2024), which
# reported". Counted over every active company: three rows moved, all three
# such quotes.
_MONTH = r'(?:January|February|March|April|May|June|July|August|September|October|November|December)'
HISTORICAL = re.compile(
    OLD_HISTORIC.pattern + r'|'
    r'\bpreviously (?:released|reported|announced|disclosed|published)\s+(?:[\w-]+\s+){0,3}?' + _OLD_WORK + r'\b|'
    r'\breported\s+(?:in|on)\s+' + _MONTH + r'\b|'
    r'\bsee\s+(?:the\s+)?(?:company\W?s\s+)?(?:press|news)\s+releases?\s+(?:dated|of|from|on)\b',
    re.I)
# And (2026-12-11, part 5) a lead-in where the hole "previously returned /
# intersected / drilled ..." it (Emperor R22093's "hole DQ26-20, which
# previously returned 15.0 m grading 61.0 g/t Au"; Sirios, FireFox, Newcore):
# counted over every active company, six rows moved, each away from such a
# figure. Not when another hole and its verb follow, whose result the figure
# is: Pinnacle R28946's "mineralization previously intersected in holes
# EPUG26030, 31 and 32, hole EPUG26083 returned 8.10 g/t Au ... including
# 37.8 g/t Au".
PREVIOUS_RESULT = re.compile(r'\bpreviously\s+(?:returned|intersected|intercepted|drilled|encountered|yielded|'
                             r'graded)\b', re.I)
_NEW_HOLE_RESULT = re.compile(r'\bholes?\s+[\w-]*\d[\w-]*,?\s+(?:returned|intersected|intercepted|cut|hit|'
                              r'yielded|encountered)\b', re.I)
# A surface sample is no drill result; in a release about sampling it is the
# release's own result (Renegade's "Reports High-Grade Mineralization and
# Visible Gold" gives channel samples), which The Release and the Record keeps.
SURFACE_SAMPLE = re.compile(r'\b(?:channel|chip|grab|rock|surface|trench)\s+(?:[\w-]+\s+)?sampl\w*', re.I)
# The metal a headline names when it states no interval of its own, after the
# company's own name is taken out ("Athena Gold Drills 1.02 Gold Over 51.8
# Meters" is gold; "GT Resources Reports Improved Nickel Grades for the LK
# Copper - Nickel - Palladium Project" is nickel, where the copper intervals
# outnumber it).
_PGM_SUMS = ('PGE', '2PGE', 'PGM', '3E', '4E', '5E')
_PGM = ('Pt', 'PtEq', 'Pd', 'PdEq') + _PGM_SUMS
HEADLINE_METALS = (
    ('gold', ('Au', 'AuEq')), ('silver', ('Ag', 'AgEq')), ('copper', ('Cu', 'CuEq')),
    ('zinc', ('Zn', 'ZnEq')), ('nickel', ('Ni', 'NiEq')), ('uranium', ('U3O8', 'eU3O8')),
    ('antimony', ('Sb',)), ('lithium', ('Li2O', 'Li')), ('tungsten', ('WO3',)), ('cobalt', ('Co',)),
    ('molybdenum', ('Mo',)), ('rare earths', ('TREO',)), ('rare earth', ('TREO',)), ('tin', ('Sn',)),
    # The metals the reader takes since 2026-12-10 (backlog run): a platinum
    # or palladium headline is answered by the group's sums too ("3E"), as
    # the releases state them.
    ('platinum', ('Pt', 'PtEq') + _PGM_SUMS), ('palladium', ('Pd', 'PdEq') + _PGM_SUMS), ('pge', _PGM),
    ('pgm', _PGM),
    ('rhodium', ('Rh',)), ('gallium', ('Ga', 'Ga2O3')), ('germanium', ('Ge',)),
    ('tantalum', ('Ta', 'Ta2O5')), ('niobium', ('Nb2O5',)), ('cesium', ('Cs2O',)), ('caesium', ('Cs2O',)),
    ('scandium', ('Sc2O3',)),
)
# By symbol too ("CORCEL DRILLS CU-AU SKARN"); not Ni, which is NI 43-101,
# nor Co or Mo, which are words.
_METAL_SYMBOLS = {'au': 'gold', 'ag': 'silver', 'cu': 'copper', 'zn': 'zinc', 'sb': 'antimony',
                  'u3o8': 'uranium', 'li2o': 'lithium', 'sn': 'tin', 'pt': 'platinum', 'pd': 'palladium'}
_METAL_TOKEN = re.compile(r'\b(' + '|'.join(w for w, _ in HEADLINE_METALS) + '|' + '|'.join(_METAL_SYMBOLS)
                          + r')\b', re.I)
# Ni is nickel when it is written as a symbol beside another ("Ni-Cu-Co-PGE",
# "Cu/Ni"), in that case: Stillwater's and Nickel North's releases had been
# read as copper (2026-12-10). Alone it may be NI 43-101.
_NICKEL_SYMBOL = re.compile(r'(?<![\w-])Ni(?=[-/–](?:Cu|Co|PGE|PGM|Au|Ag|Zn|Cr)\b)|(?<=(?:Cu|Co|Au|Ag|Zn)[-/–])Ni\b')
LEGAL_FORMS = re.compile(r'[\s,]+(?:corp(?:oration)?|inc|incorporated|ltd|limited|plc|llc|s\.?a|co)\.?$', re.I)


def name_forms(company) -> List[str]:
    """The company's name as a headline writes it: without its legal form,
    and its first two words ("Blue Lagoon Encounters ..." for Blue Lagoon
    Resources Inc.)."""
    if company is None:
        return []
    out = []
    for raw in [company.name or '', getattr(company, 'legal_name', '') or ''] + \
            list(getattr(company, 'former_names_list', None) or []):
        name = LEGAL_FORMS.sub('', (raw or '').strip())
        words = name.split()
        out += [name] + ([' '.join(words[:2])] if len(words) > 2 else [])
    return sorted({n for n in out if len(n) >= 3}, key=len, reverse=True)


# A metal word before "Mine" is a name: Honey Badger's "Confirms the PC
# Silver Mine Contains High-Grade Germanium; ... 322 ppm Germanium, 202 g/t
# Silver" is germanium (2026-12-11, part 3; one row moved over every active
# company).
_MINE_NAME = re.compile(r'\b(?:gold|silver|copper|zinc|nickel|lead|cobalt|lithium|uranium|antimony|tungsten)'
                        r'\s+mines?\b', re.I)


def named_at(headline: str, names: Iterable[str] = ()) -> List[Tuple[int, Tuple[str, ...]]]:
    """(place in the headline, symbols) of each metal the headline names, in
    order, the company's own name and a mine's name left out."""
    text = headline or ''
    for n in names:
        text = re.sub(re.escape(n), lambda m: ' ' * len(m.group()), text, flags=re.I)
    text = _MINE_NAME.sub(lambda m: ' ' * len(m.group()), text)
    found = [(m.start(), dict(HEADLINE_METALS)[_METAL_SYMBOLS.get(m.group(1).lower(), m.group(1).lower())])
             for m in _METAL_TOKEN.finditer(text)]
    found += [(m.start(), dict(HEADLINE_METALS)['nickel']) for m in _NICKEL_SYMBOL.finditer(text)]
    return sorted(found, key=lambda x: x[0])


def headline_metals(headline: str, names: Iterable[str] = ()) -> List[Tuple[str, ...]]:
    """The symbols of each metal the headline names, in the order it names
    them, the company's own name left out."""
    out = []
    for _, syms in named_at(headline, names):
        if syms not in out:
            out.append(syms)
    return out


def headline_metal(headline: str, names: Iterable[str] = ()) -> Optional[Tuple[str, ...]]:
    """The symbols of the first metal the headline names, the company's own
    name left out."""
    named = headline_metals(headline, names)
    return named[0] if named else None


def contradicted(found: List[dict]) -> set:
    """Keys of intervals whose grade and width the same text also gives under
    another metal: Argenta's R21941 states "553 g/t Ag over 1.0m" in one
    paragraph and "553 g/t Au over 1.0m" in the next. An equivalent grade
    beside its metal ("1.2 g/t Au (1.2 g/t AuEq)") is no contradiction."""
    metals: dict = {}
    for i in found:
        plain = (i['metal'] or '').replace('Eq', '')
        metals.setdefault((round(i['grade'], 4), i['unit'], round(i['length'], 3)), set()).add(plain)
    return {k for k, ms in metals.items() if len(ms - {''}) > 1}
# A sentence ends at a full stop before a capital, at a blank line, and at a
# single line break unless the line ends on a word that cannot end one or the
# next opens with a comma, a bracket or a lowercase word (2026-12-11, part 5).
# The stored text breaks lines inside a sentence where the page set a word in
# its own element: Brixton R31626's "As reported on \nNovember 16, 2026\n,
# discovery hole LM-26-477 returned ..." lost "reported on" from the lead-in
# and its quoted figure took the row. A single-letter bullet ("o CP-040: ...",
# PDF lists) is not a lowercase word: joined, a list ran into the sentence
# before it. Nor a line that opens with "within": it gives the broader
# interval of the hole just named, and joined, Eloro R24086's new 87 m took
# the lead-in of a clause about the earlier hole DSB-69. Nor a line ending on
# "within", for the same reason. Counted over every active company: a break
# ending a sentence only after punctuation moved 48 rows and lost good ones
# (Snowline R14590's headline result). With this rule, the citation rule
# (`cited_as_earlier`) and "previously returned" (`PREVIOUS_RESULT`), 65 rows
# moved, every one read: 56 to the release's own result or to none, 8 from
# one quoted or sampled figure to another, Gladiator R12302 from a
# misprinted 16% Cu to a smaller real interval; none from a right row to a
# wrong one (c:/tmp/decisions/backlog_run_2026_12_11_p5/).
_NO_SENTENCE_END_WORDS = ('on', 'of', 'to', 'in', 'at', 'the', 'a', 'an', 'dated', 'and', 'or', 'from', 'by',
                          'with', 'for', 'as')
_SENTENCE_END = re.compile(
    r'[.!?]\s+(?=[A-Z("“])|\n[ \t]*\n|(?<=\S)'
    + ''.join(rf'(?<!\b{w})(?<!\b{w.capitalize()})' for w in _NO_SENTENCE_END_WORDS)
    + r'[ \t]*\n(?![ \t]*(?:[,(\[]|(?!within\b)[a-z](?![ \t])))')


def _lead_in(text: str, start: int) -> str:
    """The sentence that leads up to `start`: a heading such as "Historical
    Drill Highlights include:" belongs to it, and so does a line that breaks
    just before the interval (Honey Badger's "historic drill intercepts such
    as" ended its line, and the interval read as new)."""
    before = (text or '')[max(0, start - 300):start].rstrip()
    ends = list(_SENTENCE_END.finditer(before))
    return before[ends[-1].end():] if ends else before


# An equivalent grade worked out again at spot prices beside the study's
# ("Using spot CuEq pricing, the intercept equates to 23.83% CuEq over 6.3
# metres, within 9.28% CuEq over 19.5 metres", Abitibi R8632, whose release
# gives 6.93% CuEq over 19.5 m at the study's prices): the higher figure took
# the row. Counted 2026-12-11 over every stored text: three releases, all
# Abitibi's, and each row was the spot figure. The sentence ends at a full
# stop only (the stored text breaks the line before ", within"), and a spot
# figure stated again without the word is the same figure ("The 23.83% CuEq
# over 6.3 m in hole 1274-17-269W5 represents ... at today's metal prices").
SPOT_PRICED = re.compile(r'\bspot\b', re.I)
_FULL_STOP = re.compile(r'[.!?]\s+(?=[A-Z("“])')


def _spot_sentence(text: str, start: int) -> bool:
    before = (text or '')[max(0, start - 300):start]
    ends = list(_FULL_STOP.finditer(before))
    return bool(SPOT_PRICED.search(before[ends[-1].end():] if ends else before))


def spot_repriced(text: str, found: List[dict]) -> set:
    """Starts of every statement of an equivalent figure that a sentence
    prices at spot, when the text also gives the same equivalent and width
    without it."""
    spot = {interval_key(i) for i in found
            if (i['metal'] or '').endswith('Eq') and _spot_sentence(text, i['start'])}
    if not spot:
        return set()
    plain = {(i['metal'], round(i['length'], 2)) for i in found if interval_key(i) not in spot}
    return {i['start'] for i in found
            if interval_key(i) in spot and (i['metal'], round(i['length'], 2)) in plain}


def quoted_as_historical(text: str, start: int, samples: bool = True) -> bool:
    """The sentence that leads up to the interval at `start` calls it
    historical or previously released (`HISTORICAL`), or, with `samples`, a
    surface sample (`SURFACE_SAMPLE`)."""
    sentence = _lead_in(text, start)
    previous = PREVIOUS_RESULT.search(sentence)
    return bool(HISTORICAL.search(sentence) or (samples and SURFACE_SAMPLE.search(sentence))
                or (previous and not _NEW_HOLE_RESULT.search(sentence, previous.end())))


def reports_result_threshold() -> float:
    from .release_type_decisions import thresholds
    return thresholds()[1]


# Jev's item kind 'unrelated' (another company's news on this company's list)
# at this probability or as its choice: Triple One's "congratulates Pirate
# Gold on major copper-gold discovery" (0.58) and Libra Lithium's
# "Congratulates Athena Gold on New Discovery" (0.69) had a drill row of the
# other company's hole; they were the only two of 3,087 rows (2026-12-10).
ANOTHER_COMPANY_P = 0.5
# A verb of new work in a headline ("intercepts" is left out: "Drill
# Intercepts From Compilation of Historic ..." uses it as a noun).
NEW_WORK = re.compile(r'\b(?:drills|drilled|drilling|intersects|intersected|hits|cuts|discover(?:s|ed|y))\b', re.I)


def another_company(release) -> bool:
    """Jev reads the release as another company's news."""
    kind = (getattr(release, 'jev_signals', None) or {}).get('item_kind') or {}
    return kind.get('choice') == 'unrelated' or ((kind.get('p') or {}).get('unrelated') or 0) >= ANOTHER_COMPANY_P


def results_gate(release, threshold: Optional[float] = None) -> str:
    """'' when Jev has read the release and reads it as reporting the
    company's own results, else why not: 'not_read', 'plan_or_notice'
    (`jev_reports_result` under the materiality threshold) or
    'another_company'. The drill rows' gate (`reason`), and since 2026-12-10
    The Release and the Record's for the intervals it sets beside a results
    claim (the owner's choice): a commencement, a budget or an acquisition
    quotes intervals no earlier release on file stated. Since 2026-12-11 a
    drill-typed release under the threshold passes when Jev, reading the
    headline and the opening of its text, reads it as reporting new results
    of its own drilling (`jev_drill_opening`, core.drill_opening): "Continues
    to Expand" says no outcome in the headline."""
    if not release.jev_release_type:
        return 'not_read'
    limit = reports_result_threshold() if threshold is None else threshold
    if release.jev_reports_result is not None and release.jev_reports_result < limit:
        opening = getattr(release, 'jev_drill_opening', None)
        if not (release.jev_release_type == 'drill_results' and opening is not None and opening >= limit):
            return 'plan_or_notice'
    if another_company(release):
        return 'another_company'
    return ''


def reason(release, threshold: Optional[float] = None, names: Optional[Iterable[str]] = None) -> str:
    """'' when the release reports drill results, else why not. The surface
    and survey words are read with the company's own name left out (`names`,
    else `name_forms`): Outcrop Silver's drill releases with no drill word in
    the headline read as surface work (2026-12-11, part 3)."""
    if not release.jev_release_type:
        return 'not_read'
    if release.jev_release_type != 'drill_results':
        return 'not_drill_results'
    gate = results_gate(release, threshold)
    if gate:
        return gate
    title = release.title or ''
    old = OLD_HISTORIC.search(title)
    if old and not NEW_WORK.search(title, 0, old.start()):
        # "Reports Historical Drill Results", "Historic Drill Hole E141": the
        # headline calls its results old work (2026-12-10). Not where a
        # clause before it reports new drilling: Emperor's "Discovery: 21.7m
        # of 35.2 g/t Au, While ... Testing Previously Unsampled Historical
        # Core", Amarc's "Intersects 60 m Grading 0.90% CuEQ and Confirms
        # ... in Historical Empress Drilling".
        return 'historical_headline'
    if names is None:
        names = name_forms(release.company) if getattr(release, 'company_id', None) else []
    for n in names:
        title = re.sub(re.escape(n), lambda m: ' ' * len(m.group()), title, flags=re.I)
    drilling = DRILL_WORD.search(title)
    if SURFACE_WORD.search(title) and not drilling:
        return 'surface_samples'
    if TRENCH_WORK.search(title) and not CORE_DRILL_WORD.search(title):
        return 'surface_samples'
    if SURVEY_WORD.search(title) and not drilling and not GRADE_IN_HEADLINE.search(title):
        return 'survey'
    if not TEXT_DRILL.search(release.full_text or ''):
        return 'no_drilling_in_text'
    return ''


def interval_key(i: dict) -> Tuple:
    return round(i['grade'], 4), i['unit'], i['metal'], round(i['length'], 3)


def headline_run(headline: str) -> List[dict]:
    """The headline's first interval that names its metal, with the grades
    that follow it in its run ("0.3 Metres of 0.1g/t Au, 1,462g/t Ag, 2.8% Pb":
    all four)."""
    found = intercepts(headline)
    first = next((k for k, i in enumerate(found) if i['metal']), None)
    if first is None:
        return []
    run = [found[first]]
    for i in found[first + 1:]:
        if not i.get('follows'):
            break
        run.append(i)
    return run


def lead_group(fresh: List[dict], headline: str, names: Iterable[str] = ()) -> Tuple[Optional[Tuple], str]:
    """((unit, metal), '') or (None, why). The headline's first interval that
    names its metal, when the text states it: of its run, the grade of the
    metal the headline names first (Equity's "High-Grade Silver, Including
    0.3 Metres of 0.1g/t Au, 1,462g/t Ag" is silver), else the run's first
    grade. Else the first metal the headline names, the one of its units and
    symbols stated most; a later metal the headline names only when the text
    states no grade without its metal, where the first one's figures may
    stand unnamed (A2 Gold's "Antimony-Gold" gives its antimony in a bracket
    the reader does not take, and its gold; Benton's "New Gold Discovery of
    2.15g/t" gives its gold with no metal and had fallen to copper). Else
    the one stated most (`stated_most`: the grade a run leads with first).
    Globex's "Including 7.0 g/t over 24.8 m" names no metal and its headline
    says gold."""
    if not fresh:
        return None, 'no_interval'
    counts = stated_most(fresh)
    named = headline_metals(headline, names)
    run = headline_run(headline)
    if run:
        # Named before the run, past the first two words, where a company's
        # name stands, its former one too ("Hercules Silver Drills 161 Meters
        # of 0.45% Cu, ... 4.4 g/t Ag" is copper).
        two = re.match(r'\s*\S+\s+\S+', headline or '')
        before = [syms for at, syms in named_at(headline, names)
                  if (two.end() if two else 0) <= at < run[0]['start']]
        pick = next((i for syms in before for i in run
                     if i['metal'] in syms and (i['unit'], i['metal']) in counts), run[0])
        if (pick['unit'], pick['metal']) in counts:
            return (pick['unit'], pick['metal']), ''
    elif not named:
        # A headline interval with no metal that the text states with one,
        # as written or rounded: Fortune Bay's "Drills 9.9 g/t over 7.0 m"
        # is the text's "9.89 g/t Au over 7.0 m", where its eight grades
        # with no metal outnumber the four with Au (2026-12-10).
        for h in intercepts(headline or ''):
            if h['metal']:
                continue
            hits = {(i['unit'], i['metal']) for i in fresh if i['metal'] and i['unit'] == h['unit']
                    and abs(i['grade'] - h['grade']) <= 0.051 and abs(i['length'] - h['length']) <= 0.051}
            if len(hits) == 1:
                return hits.pop(), ''
    read = [syms for syms in named if any(m in syms for _, m in counts)]
    if read and (read[0] == named[0] or all(m for _, m in counts)):
        group = max((k for k in counts if k[1] in read[0]), key=counts.get)
    elif named:
        # The headline's metal was not read in the text (Metals Creek's Ogden
        # gold release gave copper and silver intervals only): another metal's
        # interval would stand for the release's result.
        return None, 'headline_metal_unread'
    else:
        # A tie goes to the group that names its metal: Freegold's R29673
        # states 0.71 g/t Au over 443.7 m and as many gold grades with no
        # metal, and on the order of the text had no row (2026-12-11,
        # part 3, once a "Next" link's two gold intervals were blanked).
        group = max(counts, key=lambda k: (counts[k], bool(k[1])))
    if not group[1]:
        return None, 'no_metal'
    return group, ''


def base_metal(metal: str) -> str:
    """The metal of an equivalent: CuEq is copper's, eU3O8 uranium's."""
    if metal.endswith('Eq'):
        return metal[:-2]
    return 'U3O8' if metal == 'eU3O8' else metal


def claim_group(fresh: List[dict], quote: str, headline: str, names: Iterable[str] = ()) -> Optional[Tuple]:
    """The unit and metal The Release and the Record sets beside a quoted
    claim: the quote's own interval when it states one with its metal; else,
    when the quote names a metal, that metal (`lead_group` on the quote), as
    the headline's interval of it when the headline states one (Panoro's
    "Cu/Au/Ag Project" quote beside its headline's 221.5 m of 1.13% CuEq, as
    the drill row reads it); else the headline's (`lead_group`), the drill
    row's rule. A metal the quote names and the text gives no interval of is
    no figure, never another metal's."""
    if any(i['metal'] for i in intercepts(quote)):
        return lead_group(fresh, quote, names)[0]
    if not headline_metal(quote, names):
        return lead_group(fresh, headline, names)[0]
    group = lead_group(fresh, quote, names)[0]
    head = lead_group(fresh, headline, names)[0]
    run = {i['metal'] for i in headline_run(headline)}
    if group and head and head[1] in run and base_metal(head[1]) == base_metal(group[1]):
        return head
    return group


def lead_interval(found: List[dict], headline: str, seen: Iterable[Tuple],
                  names: Iterable[str] = ()) -> Tuple[Optional[dict], str]:
    """(interval, '') or (None, why). Of the intervals not stated before,
    those of one unit and metal (`lead_group`); the highest grade times width
    among them."""
    if not found:
        return None, 'no_interval'
    seen = set(seen)
    fresh = [i for i in found if not stated_before(i, seen)]
    if not fresh:
        return None, 'restated_only'
    group, why = lead_group(fresh, headline, names)
    if group is None:
        return None, why
    same = [i for i in fresh if (i['unit'], i['metal']) == group]
    return max(same, key=lambda i: i['grade'] * i['length']), ''


# Every metal or mineral a release may name, each with the element it
# stands for: a grade with no metal is given the release's metal only when
# its headline and text name one element and no equivalent grade. Wider than
# the reader's metals on purpose: "171 g/t" over 9 m was germanium, "13.2
# g/t" platinum equivalent, and a release that names either is no
# one-metal release. Lead only as Pb ("lead" is a verb), cobalt and
# molybdenum only as words (Co., Mo are not).
_ELEMENT_WORDS = {
    'gold': 'Au', 'silver': 'Ag', 'copper': 'Cu', 'zinc': 'Zn', 'nickel': 'Ni', 'cobalt': 'Co',
    'uranium': 'U', 'vanadium': 'V', 'molybdenum': 'Mo', 'tungsten': 'W', 'antimony': 'Sb', 'lithium': 'Li',
    'tin': 'Sn', 'platinum': 'PGM', 'palladium': 'PGM', 'rhodium': 'PGM', 'pges?': 'PGM', 'pgms?': 'PGM',
    'gallium': 'Ga', 'germanium': 'Ge', 'indium': 'In', 'tantalum': 'Ta', 'niobium': 'Nb', 'cesium': 'Cs',
    'caesium': 'Cs', 'scandium': 'Sc', 'rare[- ]earths?': 'REE', 'rees?': 'REE', 'graphite': 'C',
    'manganese': 'Mn', 'bismuth': 'Bi', 'tellurium': 'Te', 'chromium': 'Cr', 'chromite': 'Cr',
    'titanium': 'Ti', 'iron ore': 'Fe', 'magnetite': 'Fe', 'potash': 'K', 'phosphate': 'P',
    'fluorspar': 'F', 'fluorite': 'F', 'helium': 'He', 'diamonds?': 'C', 'beryllium': 'Be', 'boron': 'B',
}
_ELEMENT_SYMBOLS = {
    'Au': 'Au', 'Ag': 'Ag', 'Cu': 'Cu', 'Zn': 'Zn', 'Pb': 'Pb', 'Ni': 'Ni', 'Sn': 'Sn', 'Sb': 'Sb',
    'Pt': 'PGM', 'Pd': 'PGM', 'Rh': 'PGM', '3E': 'PGM', '4E': 'PGM', 'Ga': 'Ga', 'Ga2O3': 'Ga', 'Ge': 'Ge',
    'Ta': 'Ta', 'Ta2O5': 'Ta', 'Nb2O5': 'Nb', 'Cs2O': 'Cs', 'Sc2O3': 'Sc', 'Bi': 'Bi', 'Te': 'Te',
    'V2O5': 'V', 'U3O8': 'U', 'eU3O8': 'U', 'Li2O': 'Li', 'Li': 'Li', 'WO3': 'W', 'TREO': 'REE', 'MoS2': 'Mo',
}
_ELEMENT_WORD_RX = re.compile(r'\b(' + '|'.join(_ELEMENT_WORDS) + r')\b', re.I)
_ELEMENT_SYMBOL_RX = re.compile(r'(?<![\w-])(' + '|'.join(sorted(_ELEMENT_SYMBOLS, key=len, reverse=True))
                                + r')(?![\w₀-₉])')
_EQUIVALENT_RX = re.compile(r'equivalent|\b(?:[A-Z][a-z]?|U3O8)[\s.]?eq\b', re.I)
# "Diamond drill(ing)", "diamond core", "diamond drill holes": the method.
_DIAMOND_METHOD = re.compile(r'\bdiamonds?[- ](?:core[- ])?(?:drill\w*|core|holes?|bits?|rigs?|saw\w*)\b', re.I)
# A table's grade column headed by its metal: the metal alone on its line, a
# unit in brackets alone on a line within the next few short lines.
_TABLE_METALS = {'au': 'Au', 'gold': 'Au', 'ag': 'Ag', 'silver': 'Ag', 'cu': 'Cu', 'copper': 'Cu',
                 'zn': 'Zn', 'zinc': 'Zn', 'ni': 'Ni', 'nickel': 'Ni', 'sb': 'Sb', 'sn': 'Sn'}
_TABLE_GRADE_HEADER = re.compile(
    r'(?mi)^[ \t]*(' + '|'.join(_TABLE_METALS) + r')[ \t]*$(?=\n(?:[^\n]{0,40}\n){0,16}?[ \t]*'
    r'\((?:g/t|gpt|g/tonne|ppm|%)\)[ \t]*$)')
# The symbol a grade is given for each element it may be filled with.
# Only g/t and ppm grades are filled, and lithium in ppm is the element
# (2026-12-11; it had been Li2O, which a percentage of spodumene is).
_FILL_SYMBOL = {'Au': 'Au', 'Ag': 'Ag', 'Cu': 'Cu', 'Zn': 'Zn', 'Ni': 'Ni', 'Sn': 'Sn', 'Sb': 'Sb',
                'U': 'U3O8', 'Li': 'Li', 'W': 'WO3'}


def sole_metal(text: str, headline: str = '', names: Iterable[str] = ()) -> str:
    """The symbol a grade written with no metal stands for, when the release
    (its headline and text, the company's own names left out) names one
    element and no equivalent grade; else ''. Dynasty Gold's "1.25 g/t over
    10.5 m" (its text names gold and nothing else), Laramide's uranium "ppm"
    (2026-12-10: eight releases of 34 with no row for a grade with no metal
    gain one; Discovery Mining names gold and silver, and its grades take
    their tables' metal, `table_metal`). Uranium is "eU3O8" when that is the only form the text
    writes. "Diamond drilling" names the method, not a mineral (2026-12-11:
    it had kept Dynasty's, Mayfair's and Talisker's gold releases from
    their one metal)."""
    whole = f'{headline or ""}\n{text or ""}'
    for n in names:
        whole = re.sub(re.escape(n), ' ', whole, flags=re.I)
    whole = _DIAMOND_METHOD.sub(' ', whole)
    if _EQUIVALENT_RX.search(whole):
        return ''
    elements, symbols = set(), set()
    for m in _ELEMENT_WORD_RX.finditer(whole):
        word = m.group(1).lower()
        elements.add(next(v for k, v in _ELEMENT_WORDS.items() if re.fullmatch(k, word)))
    for m in _ELEMENT_SYMBOL_RX.finditer(whole):
        elements.add(_ELEMENT_SYMBOLS[m.group(1)])
        symbols.add(m.group(1))
    if len(elements) != 1:
        return ''
    element = elements.pop()
    if element == 'U' and symbols == {'eU3O8'}:
        return 'eU3O8'
    if element == 'U' and 'eU3O8' in symbols:
        return ''
    return _FILL_SYMBOL.get(element, '')


def with_metal(found: List[dict], metal: str) -> List[dict]:
    """`found` with `metal` given to each g/t or ppm grade written with
    none; unchanged when `metal` is ''."""
    if not metal:
        return found
    return [dict(i, metal=metal, filled=True) if not i['metal'] and i['unit'] in ('g/t', 'ppm') else i
            for i in found]


def written_key(i: dict) -> Tuple:
    """`interval_key` as the text writes the interval: a metal `with_metal`
    gave it is left out."""
    return (round(i['grade'], 4), i['unit'], '', round(i['length'], 3)) if i.get('filled') else interval_key(i)


def stated_before(i: dict, seen) -> bool:
    """An earlier release stated the interval: `seen` holds the intervals of
    earlier texts as written. Not filled with their own one metal: Revival's
    R3895 carries a "Next" link to R3894, "1.4 g/T Oxide Gold Over 44.2
    Meters", whose grade names no metal, and filled with gold it read as
    R3894's own headline interval stated a release earlier (2026-12-10)."""
    return interval_key(i) in seen or written_key(i) in seen


_HEADLINE_FOLD = str.maketrans({'’': "'", '‘': "'", '“': '"', '”': '"', '–': '-', '—': '-', '\xa0': ' '})
_HEADLINE_CHAR = {"'": "['’‘]", '’': "['’‘]", '‘': "['’‘]", '"': '["“”]', '“': '["“”]', '”': '["“”]',
                  '-': '[-–—]', '–': '[-–—]', '—': '[-–—]'}
HEADLINE_MIN_CHARS = 25


def _fold(text: str) -> str:
    return re.sub(r'\s+', ' ', (text or '').translate(_HEADLINE_FOLD)).strip().casefold()


def interval_headlines(company_id) -> List[Tuple[Tuple[date, int], str, 're.Pattern']]:
    """The company's shown headlines that state an interval, each with its
    place in the company's order ((date, id)), its folded form and a pattern
    that finds it in a text whatever its spacing, case, quotes and dashes."""
    from .models import NewsRelease
    out = []
    rows = (NewsRelease.objects.filter(NewsRelease.shown_q(), company_id=company_id)
            .values_list('release_date', 'id', 'title'))
    for day, rid, title in rows:
        folded = _fold(title)
        if len(folded) < HEADLINE_MIN_CHARS or not intercepts(title or ''):
            continue
        out.append(((day, rid), folded, headline_pattern(title)))
    return out


def headline_pattern(title: str) -> 're.Pattern':
    """`title` found whatever its spacing, case, quotes and dashes."""
    words = (title or '').split()
    return re.compile(r'\s+'.join(''.join(_HEADLINE_CHAR.get(ch, re.escape(ch)) for ch in w) for w in words), re.I)


def without_later_headlines(text: str, place: Tuple[date, int], title: str, heads) -> str:
    """`text` with the headline of each later release of the company
    (`interval_headlines`, after `place`) blanked, its length and line breaks
    kept: a "Next" link, a recent-news sidebar or a site's list rendered when
    the text was fetched (2026-12-11, part 3). Counted that day: 828 such
    headlines in 704 stored texts (NexGold 166, Eagle Plains 136, Aurania
    101), every one making the later release's own headline interval
    "stated before" (Radisson R22063's 68.24 g/t Au over 6.2 m sat in twenty
    older texts' sidebars; NexGold R4552 of 2024 carried two November 2026
    headlines). A headline the release's own holds, spaces aside, is the
    same release again and is left: RPX's R31856 three days after R22652,
    its headline cut short; Adyton's correction; Lahontan's "1.00 g/t AuEq"
    beside "1.00 g/t Au Eq" the same day."""
    own = re.sub(r'\s', '', _fold(title))
    folded = None
    for at, head, pattern in heads:
        if at <= place or re.sub(r'\s', '', head) in own:
            continue
        if folded is None:
            folded = _fold(text)
        if head in folded:
            text = pattern.sub(lambda m: re.sub(r'[^\n]', ' ', m.group(0)), text)
    return text


# A figure the release cites as an earlier release's (2026-12-11, part 5):
# "OB-24-324, which intersected 27.61 g/t Au over 6.0 metres at Trend #1 (see
# Radisson news release dated October 30, 2024)". The citation comes after
# the figure, so the lead-in test never saw it.
CITATION = re.compile(r'\(\s*see\s+[^()]{0,60}?\b(?:press|news)\s+releases?\b[^()]{0,40}\)', re.I)
# A citation that holds the figures itself ("(see May 3, 2022, news release
# reporting 13.2 meters of 2.31% Ni, 0.82 g/t Au ...)", Stillwater).
CITATION_SPAN = re.compile(r'\(\s*see\s+[^()]{0,60}?\b(?:press|news)\s+releases?\b[^()]{0,400}\)', re.I)
_CITATION_STOP = re.compile(r'[.!?]\s+(?=[A-Z("“])|\n[ \t]*\n')
# Between a figure and a citation, these say the citation is another hole's:
# "hole DQ26-52, of 24.1 m grading 2.6 g/t Au, is in close proximity to the
# previously reported DQ26-33, 34, 35 (see Press Release ...)" (Emperor and
# Globex), Cassiar's "... 80 m down plunge of a broad high-grade intercept
# encountered in drill hole 22TA-180 ... (see NEWS RELEASE ...)".
_OTHER_HOLE = re.compile(r'\b(?:previously|earlier|prior)\b', re.I)
_DRILL_VERB = re.compile(r'\b(?:returned|returning|returns|intersected|intersecting|intersects|intercepted|'
                         r'intercepting|intercepts|encountered|yielded|drilled|hit|hits|cut|cuts|graded|compared|'
                         r'versus|vs)\b', re.I)


def cited_as_earlier(text: str, found: List[dict], headline: str = '') -> set:
    """Keys of the intervals the text cites as an earlier release's: the one
    a '(see ... press / news release ...)' citation follows, before the next
    interval and inside its sentence, unless another hole or a verb of
    drilling stands between them; the intervals of the list the citation
    closes, back across gaps of list words ("AL26-180 (5.30 m of 633 g/t
    AgEq) and hole AL26-188 (5.80 m of 658 g/t AgEq) (see ...)", Minaurum;
    "74.3 metres of 1.0 g/t Au as well as ... such as 10.7 metres of 20.46
    g/t Au and 1.52 metres of 137.5 g/t Au (See ...)", Sitka); and every
    interval inside a citation. Not one the headline states, its metal aside
    (Cassiar writes "23.6 m of 4.19 g/t" there). Counted over every active
    company on 2026-12-11 (part 5): 41 rows moved, 40 to the release's own
    result or to none, one from one quoted figure to another (Pacific Ridge
    R6979), every one read."""
    if not found or 'see' not in (text or '').lower():
        return set()
    leads = sorted(i['start'] for i in found if not i.get('follows'))
    order = sorted(found, key=lambda i: i['start'])
    starts = set()
    for n, i in enumerate(order):
        nxt = next((s for s in leads if s > i['start']), len(text))
        stop = _CITATION_STOP.search(text, i['start'])
        end = min(nxt, stop.start() + 1 if stop else len(text), i['start'] + 400)
        m = CITATION.search(text, i['start'], end)
        if not m:
            continue
        between = text[i['start'] + len(i['text']):m.start()]
        if _OTHER_HOLE.search(between) or _DRILL_VERB.search(between):
            continue
        starts.add(i['start'])
        cur = i
        for p in reversed(order[:n]):
            gap = text[p['start'] + len(p['text']):cur['start']]
            if (len(gap) > 150 or _CITATION_STOP.search(gap) or CITATION.search(gap) or _DRILL_VERB.search(gap)
                    or _OTHER_HOLE.search(gap)):
                break
            starts.add(p['start'])
            cur = p
    spans = [(m.start(), m.end()) for m in CITATION_SPAN.finditer(text)]
    starts |= {i['start'] for i in found if any(a < i['start'] < b for a, b in spans)}
    if not starts:
        return set()
    stated = {(round(h['grade'], 4), h['unit'], round(h['length'], 3)) for h in intercepts(headline)}
    return {interval_key(i) for i in found if i['start'] in starts
            and (round(i['grade'], 4), i['unit'], round(i['length'], 3)) not in stated}


def own_intervals(text: str, found: Optional[List[dict]] = None, samples: bool = True,
                  headline: str = '') -> List[dict]:
    """The intervals `text` states as its own: none whose sentence calls it
    historical or previously released, nor (`samples`) a surface sample,
    none it also gives under another metal. An interval one sentence calls
    historical work (`OLD_HISTORIC`) or a surface sample is left out wherever
    the text states it (South Pacific's 152 m @ 1.17% Cu is "historical
    results" in its highlights and a plain "highlight intercept" further
    down), unless the headline states it: "previously reported hole X,
    returning ..." describes where a new hole is, and spread from it the rule
    took the headline's own interval from five releases (Awalé's, Legacy's,
    South Pacific's of 2026-08-24; replay v3, 2026-12-10)."""
    found = intercepts(text) if found is None else found
    bad = contradicted(found)
    claimed = {interval_key(i) for i in intercepts(headline)}
    spread, quoted = set(), set()
    prev = None
    for i in found:
        sentence = _lead_in(text, i['start'])
        old = bool(OLD_HISTORIC.search(sentence) or (samples and SURFACE_SAMPLE.search(sentence)))
        historical = quoted_as_historical(text, i['start'], samples)
        if prev is not None and not _SENTENCE_END.search(text, prev[0]['start'], i['start']):
            # A list goes on in its sentence across the line break that
            # opens it: Honey Badger's "historic drill intercepts such as
            # \n77.7 g/t Ag over ... (DDH 70-18) and 70.7 g/t Ag over ..."
            # read its second item as new (R15733, 2026-12-10).
            old, historical = old or prev[1], historical or prev[2]
        if old:
            spread.add(interval_key(i))
        if historical:
            quoted.add(i['start'])
        prev = (i, old, historical)
    # A figure the text cites as an earlier release's is old wherever it
    # is stated (Cabral R31259 quotes the 20.7 m of DDH387 twice before the
    # citation).
    spread |= cited_as_earlier(text, found, headline)
    spread -= claimed
    quoted |= spot_repriced(text, found)
    return [i for i in found if i['start'] not in quoted
            and interval_key(i) not in spread
            and (round(i['grade'], 4), i['unit'], round(i['length'], 3)) not in bad]


def table_metal(text: str) -> str:
    """The metal a release's tables give their grade column, when they name
    one: a line holding only the metal, a unit in brackets on a line of its
    own a few short lines below ("Au\\nNotes\\n(m)\\n(m)\\n(g/t)", Discovery
    Mining's and Talisker's tables). '' when no table names a metal or they
    name more than one."""
    found = {_TABLE_METALS[m.group(1).lower()] for m in _TABLE_GRADE_HEADER.finditer(text or '')}
    return found.pop() if len(found) == 1 else ''


def release_intervals(text: str, headline: str = '', names: Iterable[str] = ()) -> List[dict]:
    """The intervals `text` states (`intercepts`), a grade with no metal
    given the release's one metal (`sole_metal`), else the one metal its
    tables head a grade column with (`table_metal`, 2026-12-11: Discovery
    Mining writes "9.16 gpt over 25.9m" and names gold only in its tables'
    "Au (g/t)" column)."""
    found = intercepts(text)
    if any(not i['metal'] for i in found):
        found = with_metal(found, sole_metal(text, headline, names) or table_metal(text))
    return found


def new_intervals(release) -> List[dict]:
    """The release's own intervals less those an earlier release of the
    company stated (its shown releases with a stored text dated before it, or
    the same day and stored first), as `rows_for` reads them. A surface
    sample counts unless the headline names drilling: then it is context."""
    from django.db.models import Q

    from .models import NewsRelease
    names = name_forms(release.company) if release.company_id else []
    text = release.full_text or ''
    heads = interval_headlines(release.company_id) if release.company_id else []
    if heads and release.release_date:
        text = without_later_headlines(text, (release.release_date, release.id or 0), release.title or '', heads)
    own = own_intervals(text, release_intervals(text, release.title or '', names),
                        samples=bool(DRILL_WORD.search(release.title or '')), headline=release.title or '')
    if not own or not release.company_id:
        return own
    earlier = (NewsRelease.objects.filter(NewsRelease.shown_q(), company_id=release.company_id)
               .exclude(full_text='').exclude(pk=release.pk)
               .filter(Q(release_date__lt=release.release_date)
                       | Q(release_date=release.release_date, id__lt=release.id))
               .values_list('release_date', 'id', 'title', 'full_text'))
    seen = set()
    for day, rid, title, text in earlier.iterator(chunk_size=200):
        seen.update(interval_key(i) for i in intercepts(without_later_headlines(text, (day, rid), title or '', heads)))
    return [i for i in own if not stated_before(i, seen)]


def figure(x: float) -> str:
    """A grade or a width as the release wrote it, trailing zeros aside:
    0.081 stays 0.081 (release_record._g rounds to two places), 1029 is
    1,029."""
    s = f'{x:,.3f}'.rstrip('0').rstrip('.')
    return s if s not in ('', '-0') else '0'


def interval_text(i: dict) -> str:
    """The interval as the release writes it: a width in feet stays in feet
    (`length` is metres for every comparison)."""
    grade = f"{figure(i['grade'])}%" if i['unit'] == '%' else f"{figure(i['grade'])} {i['unit']}"
    if i.get('length_unit') == 'ft':
        return f"{grade} {i['metal']} over {figure(i['written_length'])} ft"
    return f"{grade} {i['metal']} over {figure(i['length'])} m"


def date_text(d: date) -> str:
    return f'{d:%b} {d.day}, {d.year}'


def rows_for(company, today: Optional[date] = None) -> Tuple[List[dict], Counter]:
    """Every row of the window, newest first, and the reasons the other
    releases of the window have none. Releases before the window are read
    only for the intervals they stated."""
    from .models import NewsRelease
    from .trading_calendar import today_et
    since = (today or today_et()) - timedelta(days=WINDOW_DAYS)
    threshold = reports_result_threshold()
    qs = (NewsRelease.objects.filter(NewsRelease.shown_q(), company_id=company.id)
          .exclude(full_text='')
          .only('id', 'title', 'release_date', 'url', 'full_text', 'jev_release_type', 'jev_reports_result',
                'jev_drill_opening', 'jev_signals')
          .order_by('release_date', 'id'))
    names = name_forms(company)
    heads = interval_headlines(company.id)
    seen, rows, why = set(), [], Counter()
    for r in qs.iterator(chunk_size=200):
        text = without_later_headlines(r.full_text, (r.release_date, r.id), r.title or '', heads)
        found = release_intervals(text, r.title or '', names)
        if r.release_date >= since:
            no = reason(r, threshold, names)
            if not no:
                own = own_intervals(text, found, headline=r.title or '')
                best, no = lead_interval(own, r.title or '', seen, names)
                if no == 'no_interval' and found:
                    no = 'historical_or_contradicted'
                if best:
                    rows.append({
                        'release_id': r.id,
                        'date': r.release_date.isoformat(),
                        'date_text': date_text(r.release_date),
                        'title': ' '.join((r.title or '').split()),
                        'url': r.url or '',
                        'interval': interval_text(best),
                        'grade': best['grade'], 'unit': best['unit'], 'metal': best['metal'],
                        'length': best['length'],
                    })
            if no:
                why[no] += 1
        seen.update(written_key(i) for i in found)
    rows.reverse()
    return rows, why


def section(company, today: Optional[date] = None) -> dict:
    """The section's payload: `rows` empty when there is nothing to show (the
    page then draws no section)."""
    rows, _ = rows_for(company, today)
    shown = rows[:MAX_ROWS]
    out = {'company_id': company.id, 'heading': HEADING, 'rows': shown, 'total': len(rows)}
    if not shown:
        return out
    n = len(rows)
    releases = 'release' if n == 1 else 'releases'
    if n > len(shown):
        lead = (f'{n} {company.name} {releases} of the past four years report drill results; '
                f'the newest {len(shown)} are listed here.')
    else:
        lead = f'{n} {company.name} {releases} of the past four years report drill results.'
    out.update({
        'lead': lead + (' Each row gives the interval with the highest grade times width that the release '
                        'states, in its own figures.'),
        'note': ('Widths are drilled lengths unless a release says they are true widths. An interval a '
                 'later release repeats is listed once, under the release that first stated it.'),
        'guide': {'before': 'Grade, width and grade times width are explained in ',
                  'text': 'how to read drill results', 'href': GUIDE_URL, 'after': '.'},
    })
    return out
