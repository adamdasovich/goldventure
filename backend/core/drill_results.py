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
  sharing one width), those of one unit and metal: the headline's first
  interval's; else the metal the headline names, by word or symbol, the
  company's own name taken out ("Athena Gold Drills 1.02 Gold Over 51.8
  Meters"); else the unit and metal stated most. The highest grade times
  width among them (gram-metres or %-metres), as The Release and the Record
  reads it. A headline metal the text gives no interval of means no row
  (67: Metals Creek's Ogden gold release gave copper and silver only).
- Left out of the choice: an interval an earlier release of the company
  already stated (same grade, unit, metal and length; later releases restate
  old ones, Onyx's 69.6 m of 3.4 g/t Au in R17134 and R13616; 216 releases
  had nothing else); one whose own sentence calls it historical, previously
  released or a surface sample (`HISTORICAL`; Faraday's R28489, Galway's
  R12219, Red Pine's channel sample); one the text also gives under another
  metal (`contradicted`: Argenta's "553 g/t Ag" and "553 g/t Au" over 1.0 m).
- The interval names its metal or the release has no row: "171 g/t" over
  9 m was germanium, "13.2 g/t" platinum equivalent (73 releases). Taking
  another metal's interval instead went wrong (NevGold's "1.06 G/T Oxide Au"
  fell to an antimony interval).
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

from .release_record import intercepts

WINDOW_DAYS = 1461  # four years
MAX_ROWS = 12
HEADING = 'Drill results on file'
GUIDE_URL = '/guides/how-to-interpret-mining-drill-results'

DRILL_WORD = re.compile(r'\b(?:drill\w*|holes?|core|DDH|RC|diamond|intercept\w*|intersect\w*)\b', re.I)
SURFACE_WORD = re.compile(r'\b(?:trench\w*|channel|grab|chip|soil|outcrop|boulder|prospecting|mapping|'
                          r'sampl\w*|till|surface (?:exploration|work|results|program\w*)|(?:on|at) surface)\b',
                          re.I)
SURVEY_WORD = re.compile(r'(?i:\b(?:geophysic\w*|surveys?|magnetic\w*|magnetometr\w*|airborne|lidar|geochemi\w*|'
                         r'gravity|radiometric|hyperspectral|drone)\b)|\bIP\b')
GRADE_IN_HEADLINE = re.compile(r'\d\s?(?:g/t|gpt|%|ppm)', re.I)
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
HISTORICAL = re.compile(
    r'\bhistoric(?:al)?\s+(?:[\w-]+\s+){0,2}?' + _OLD_WORK + r'\b|\bhistorically\b|'
    r'\bpreviously (?:released|reported|announced|disclosed|published)\s+(?:[\w-]+\s+){0,3}?' + _OLD_WORK + r'\b|'
    r'\b(?:channel|chip|grab|rock|surface|trench)\s+(?:[\w-]+\s+)?sampl\w*', re.I)
# The metal a headline names when it states no interval of its own, after the
# company's own name is taken out ("Athena Gold Drills 1.02 Gold Over 51.8
# Meters" is gold; "GT Resources Reports Improved Nickel Grades for the LK
# Copper - Nickel - Palladium Project" is nickel, where the copper intervals
# outnumber it).
HEADLINE_METALS = (
    ('gold', ('Au', 'AuEq')), ('silver', ('Ag', 'AgEq')), ('copper', ('Cu', 'CuEq')),
    ('zinc', ('Zn', 'ZnEq')), ('nickel', ('Ni', 'NiEq')), ('uranium', ('U3O8', 'eU3O8')),
    ('antimony', ('Sb',)), ('lithium', ('Li2O',)), ('tungsten', ('WO3',)), ('cobalt', ('Co',)),
    ('molybdenum', ('Mo',)), ('rare earth', ('TREO',)),
)
# By symbol too ("CORCEL DRILLS CU-AU SKARN"); not Ni, which is NI 43-101,
# nor Co or Mo, which are words.
_METAL_SYMBOLS = {'au': 'gold', 'ag': 'silver', 'cu': 'copper', 'zn': 'zinc', 'sb': 'antimony',
                  'u3o8': 'uranium', 'li2o': 'lithium'}
_METAL_TOKEN = re.compile(r'\b(' + '|'.join(w for w, _ in HEADLINE_METALS) + '|' + '|'.join(_METAL_SYMBOLS)
                          + r')\b', re.I)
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


def headline_metal(headline: str, names: Iterable[str] = ()) -> Optional[Tuple[str, ...]]:
    """The symbols of the first metal the headline names, the company's own
    name left out."""
    text = headline or ''
    for n in names:
        text = re.sub(re.escape(n), ' ', text, flags=re.I)
    m = _METAL_TOKEN.search(text)
    if not m:
        return None
    word = m.group(1).lower()
    return dict(HEADLINE_METALS)[_METAL_SYMBOLS.get(word, word)]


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
_SENTENCE_END = re.compile(r'[.!?]\s+(?=[A-Z("“])|\n')


def quoted_as_historical(text: str, start: int) -> bool:
    """The sentence that leads up to the interval at `start` calls it
    historical, previously released or a surface sample (`HISTORICAL`; a
    heading such as "Historical Drill Highlights include:" belongs to that
    sentence)."""
    before = (text or '')[max(0, start - 300):start]
    ends = list(_SENTENCE_END.finditer(before))
    return bool(HISTORICAL.search(before[ends[-1].end():] if ends else before))


def reports_result_threshold() -> float:
    from .release_type_decisions import thresholds
    return thresholds()[1]


def reason(release, threshold: Optional[float] = None) -> str:
    """'' when the release reports drill results, else why not."""
    if not release.jev_release_type:
        return 'not_read'
    if release.jev_release_type != 'drill_results':
        return 'not_drill_results'
    limit = reports_result_threshold() if threshold is None else threshold
    if release.jev_reports_result is not None and release.jev_reports_result < limit:
        return 'plan_or_notice'
    title = release.title or ''
    drilling = DRILL_WORD.search(title)
    if SURFACE_WORD.search(title) and not drilling:
        return 'surface_samples'
    if SURVEY_WORD.search(title) and not drilling and not GRADE_IN_HEADLINE.search(title):
        return 'survey'
    if not TEXT_DRILL.search(release.full_text or ''):
        return 'no_drilling_in_text'
    return ''


def interval_key(i: dict) -> Tuple:
    return round(i['grade'], 4), i['unit'], i['metal'], round(i['length'], 3)


def lead_interval(found: List[dict], headline: str, seen: Iterable[Tuple],
                  names: Iterable[str] = ()) -> Tuple[Optional[dict], str]:
    """(interval, '') or (None, why). Of the intervals not stated before,
    those of one unit and metal: the headline's first interval's when it is
    among them; else of the metal the headline names, the one stated most;
    else the one stated most. The highest grade times width among them."""
    if not found:
        return None, 'no_interval'
    seen = set(seen)
    fresh = [i for i in found if interval_key(i) not in seen]
    if not fresh:
        return None, 'restated_only'
    counts = Counter((i['unit'], i['metal']) for i in fresh)
    lead = intercepts(headline)
    named = headline_metal(headline, names)
    if lead and (lead[0]['unit'], lead[0]['metal']) in counts:
        unit, metal = lead[0]['unit'], lead[0]['metal']
    elif named and any(m in named for _, m in counts):
        unit, metal = max((k for k in counts if k[1] in named), key=counts.get)
    elif named:
        # The headline's metal was not read in the text (Metals Creek's Ogden
        # gold release gave copper and silver intervals only): another metal's
        # interval would stand for the release's result.
        return None, 'headline_metal_unread'
    else:
        unit, metal = max(counts, key=counts.get)
    if not metal:
        return None, 'no_metal'
    same = [i for i in fresh if (i['unit'], i['metal']) == (unit, metal)]
    return max(same, key=lambda i: i['grade'] * i['length']), ''


def figure(x: float) -> str:
    """A grade or a width as the release wrote it, trailing zeros aside:
    0.081 stays 0.081 (release_record._g rounds to two places), 1029 is
    1,029."""
    s = f'{x:,.3f}'.rstrip('0').rstrip('.')
    return s if s not in ('', '-0') else '0'


def interval_text(i: dict) -> str:
    grade = f"{figure(i['grade'])}%" if i['unit'] == '%' else f"{figure(i['grade'])} {i['unit']}"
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
          .only('id', 'title', 'release_date', 'url', 'full_text', 'jev_release_type', 'jev_reports_result')
          .order_by('release_date', 'id'))
    names = name_forms(company)
    seen, rows, why = set(), [], Counter()
    for r in qs.iterator(chunk_size=200):
        found = intercepts(r.full_text)
        if r.release_date >= since:
            no = reason(r, threshold)
            if not no:
                bad = contradicted(found)
                own = [i for i in found if not quoted_as_historical(r.full_text, i['start'])
                       and (round(i['grade'], 4), i['unit'], round(i['length'], 3)) not in bad]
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
        seen.update(interval_key(i) for i in found)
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
