"""
Phrase of the Week (the Socrates Personality Layer doc, section 7; built
2026-12-05): a practice found in at least three releases from at least three
companies in the past 7 days, the record's own figures beside it, a fictional
example, and a closing line. The editor publishes it with the Friday
Snapshot and the Friday post; nothing publishes it automatically.

The doc's guards, and where each is kept:

- Selection: a practice qualifies in a week only with three or more rows
  from three or more companies (`qualifies`). It is a practice from the
  catalogue below, never one company's release and never a person.
- Examples: the entry names no real company. The example is the editor's,
  printed after "An example, fictional:", and refused when it names a
  company on file (name, legal name or a former name) or a person on the
  management table (`example_problems`). No quote is offered, so the
  exclusions the doc names for a real company (a trading halt, insolvency,
  litigation over its disclosure, the Core Shack's company of the week) have
  nothing to act on.
- Paid and unpaid alike: no query here reads the Core Shack, a company plan
  or a subscription.
- Fact-check: every figure is a saved query (a function of the catalogue,
  run for the week), with the rows behind it kept on the entry. Publish runs
  them again; a changed figure is refused until the editor has read the new
  one (`figures_hash`). Each figure links to its rows on the entry's page.
- Publishing: `publish` is called by the editor's click only. The Snapshot's
  email carries a published entry (`email_block_html`) and the Friday post on
  X gets it as a reply (`post_reply_to_weekly`).
- Corrections: `PhraseCorrection` rows, printed under the entry with the date.

Templates are fixed sentences filled with figures, never model text. The
doc's sample ("26 of 40 'up to' rounds closed below the headline, at a median
of 64%") was illustrative: measured on 2026-12-05, of 47 such rounds closed in
90 days 9 closed below the amount first announced and the median closed at
100% of it. The "up to" template therefore states below, at and above.

"Fully funded" is not in the catalogue: its rate of a raise within 12 months
(69% in 2025) is the rate of every release of the same days, and the doc's
risk review warns that the line implies hypocrisy where the claim was
accurate.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

SITE = 'https://juniorminingintelligence.com'
WEEK_DAYS = 7
RECORD_DAYS = 90
MIN_ROWS = 3
MIN_COMPANIES = 3
# A record figure over fewer rows than this is a thin sample: not published.
MIN_RECORD_ROWS = 10
# A practice published in the last REPEAT_DAYS is not the default choice.
REPEAT_DAYS = 28
SENTENCE_MAX = 320
EXAMPLE_LABEL = 'An example, fictional:'
X_UTM = 'utm_source=x&utm_medium=social&utm_campaign=phrase_week'
EMAIL_UTM = 'utm_source=email&utm_medium=email&utm_campaign=phrase_week'


# ---------------------------------------------------------------------------
# Weeks
# ---------------------------------------------------------------------------

def friday_on_or_after(day: date) -> date:
    return day + timedelta(days=(4 - day.weekday()) % 7)


def friday_on_or_before(day: date) -> date:
    return day - timedelta(days=(day.weekday() - 4) % 7)


def week_window(week_ending: date) -> Tuple[date, date]:
    """The past 7 days: Saturday to the Friday, both included."""
    return week_ending - timedelta(days=WEEK_DAYS - 1), week_ending


def record_window(week_ending: date) -> Tuple[date, date]:
    return week_ending - timedelta(days=RECORD_DAYS - 1), week_ending


# ---------------------------------------------------------------------------
# Rows and figures
# ---------------------------------------------------------------------------

def _release_row(r, sentence: str = '', verdict: Optional[bool] = None) -> dict:
    row = {
        'kind': 'release',
        'id': r.id,
        'company_id': r.company_id,
        'company': r.company.name,
        'date': r.release_date.isoformat(),
        'title': r.title,
        'url': r.url or '',
    }
    if sentence:
        row['sentence'] = sentence[:SENTENCE_MAX]
    if verdict is not None:
        row['verdict'] = verdict
    return row


def _fmt_amount(amount) -> str:
    """C$5.00M / C$450K, the round's own currency (CAD for this table)."""
    try:
        n = float(amount)
    except (TypeError, ValueError):
        return ''
    if n >= 1_000_000:
        return f'C${n / 1_000_000:,.2f}M'
    if n >= 1_000:
        return f'C${n / 1_000:,.0f}K'
    return f'C${n:,.0f}'


@dataclass
class Figure:
    """A figure and the rows behind it: the row set it counts (`set`), and
    for a part of it the verdict its rows carry (`where`)."""
    value: float
    display: str
    set: str
    where: Optional[object] = None

    def as_dict(self) -> dict:
        d = {'value': self.value, 'display': self.display, 'set': self.set}
        if self.where is not None:
            d['where'] = self.where
        return d


def _count(rows: List[dict], set_name: str, where=None) -> Figure:
    picked = rows if where is None else [r for r in rows if r.get('verdict') == where]
    return Figure(len(picked), str(len(picked)), set_name, where)


def _companies(rows: List[dict]) -> int:
    return len({r['company_id'] for r in rows})


def rows_of(result: dict, key: str) -> List[dict]:
    """The rows behind figure `key` of a stored result ({figures, sets})."""
    fig = (result.get('figures') or {}).get(key) or {}
    rows = (result.get('sets') or {}).get(fig.get('set')) or []
    if 'where' in fig:
        rows = [r for r in rows if r.get('verdict') == fig['where']]
    return rows


# ---------------------------------------------------------------------------
# Text: the release without its boilerplate, and the sentence that says it
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT = re.compile(r'(?<=[.!?])\s+(?=[A-Z"“(\d])|\n+')


def _body(text: str) -> str:
    from .adjective_assay import clean
    return clean(text or '').body


def first_sentence(title: str, text: str, phrase: re.Pattern) -> str:
    """The first sentence that says the phrase: the headline when it does,
    else the release's own text (its boilerplate left out)."""
    if phrase.search(title or ''):
        return ' '.join((title or '').split())
    for sentence in _SENTENCE_SPLIT.split(_body(text)):
        if phrase.search(sentence):
            return ' '.join(sentence.split())
    return ''


_NUM = r'\d[\d,]*(?:\.\d+)?'
GRADE_RE = re.compile(
    _NUM + r'\s?(?:g/t|gpt|g/tonne|grams per tonne|oz/t|opt|oz/ton|ppm|ppb|percent\b|'
    r'%(?![-\s]?(?:owned|interest|ownership|stake|of the|equity)))', re.I)
_AREA_RE = re.compile(
    _NUM + r'\s?(?:ha\b|hectares?|km2|km²|sq\.?\s?km|square kilomet\w+|square miles?|acres?|'
    r'(?:mineral )?claims?\b|(?:mining )?concessions?\b|licences?\b|licenses?\b)', re.I)
# Kilometres are a size only as strike or extent: "110 km of strike",
# "spans 110 kilometres along", never a distance ("26 km from", "30 km
# apart", "75 kilometres northeast of").
_KM_RE = re.compile(_NUM + r'\s?(?:km|kilomet\w+)\b(?P<after>[^.;]{0,40})', re.I)
_KM_SIZE_AFTER = re.compile(r'^\s*(?:of\s+)?(?:(?:prospective|contiguous|continuous|mineralized|favourable|'
                            r'favorable)\s+)?(?:strike|trend|long|in length|along|of the [\w-]+ (?:belt|trend|'
                            r'shear|fault|corridor))', re.I)
_LENGTH_RE = re.compile(_NUM + r'\s?(?:m\b|metres?|meters?|ft\b|feet)', re.I)
_DEPTH_WORD = re.compile(r'\b(?:depths?|deep|below (?:the )?surface|from (?:the )?surface|of (?:the )?surface|'
                         r'vertical(?:ly)?|bedrock surface)\b', re.I)


def gives_grade(sentence: str) -> bool:
    return bool(GRADE_RE.search(sentence))


def gives_size(sentence: str) -> bool:
    if _AREA_RE.search(sentence):
        return True
    return any(_KM_SIZE_AFTER.search(m.group('after')) for m in _KM_RE.finditer(sentence))


def gives_depth(sentence: str) -> bool:
    return bool(_LENGTH_RE.search(sentence) and _DEPTH_WORD.search(sentence))


# ---------------------------------------------------------------------------
# Saved queries: releases that say a word
# ---------------------------------------------------------------------------

def _releases_saying(phrase: re.Pattern, db_hint: str, lo: date, hi: date, headline_only: bool = False):
    """Releases of active companies dated lo..hi that say the phrase in the
    headline or in the text before the boilerplate, with that sentence
    (the headline alone with `headline_only`)."""
    from .models import NewsRelease
    where = Q(title__iregex=db_hint) if headline_only else Q(title__iregex=db_hint) | Q(full_text__iregex=db_hint)
    qs = (NewsRelease.objects.filter(release_date__gte=lo, release_date__lte=hi, company__is_active=True)
          .filter(where)
          .exclude(body_status='rejected')
          .select_related('company')
          .only('id', 'company_id', 'company__name', 'release_date', 'title', 'url', 'full_text')
          .order_by('-release_date', 'id'))
    out = []
    for r in qs:
        if headline_only:
            sentence = ' '.join((r.title or '').split()) if phrase.search(r.title or '') else ''
        else:
            sentence = first_sentence(r.title, r.full_text, phrase)
        if sentence:
            out.append((r, sentence))
    return out


def word_practice_figures(phrase: re.Pattern, db_hint: str, test: Callable[[str], bool],
                          week_ending: date, headline_only: bool = False):
    lo, hi = week_window(week_ending)
    week = [_release_row(r, s) for r, s in _releases_saying(phrase, db_hint, lo, hi, headline_only)]
    rlo, rhi = record_window(week_ending)
    record = [_release_row(r, s, test(s))
              for r, s in _releases_saying(phrase, db_hint, rlo, rhi, headline_only)]
    figs = {
        'week': _count(week, 'week'),
        'week_companies': Figure(_companies(week), str(_companies(week)), 'week'),
        'record': _count(record, 'record'),
        'with': _count(record, 'record', True),
    }
    return figs, {'week': week, 'record': record}


# ---------------------------------------------------------------------------
# Saved queries: financings
# ---------------------------------------------------------------------------

MONEY_RE = r'(?:C\$|CA\$|CAD\s?\$?|US\$|A\$|\$)\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:million|M)\b)?'
UP_TO_RE = re.compile(r'\bup to (?:an aggregate of |aggregate gross proceeds of |gross proceeds of )?'
                      + MONEY_RE, re.I)
_FIN_WORDS = re.compile(r'placement|offering|financing|bought deal|private|proceeds', re.I)
ANNOUNCE_SLACK_DAYS = 3


def announcing_release(f):
    """The release that announced round `f`: its source flag's when dated
    within three days of the announced date, else the company's release of
    those days that names a financing in its headline."""
    from .models import NewsRelease
    lo = f.announced_date - timedelta(days=ANNOUNCE_SLACK_DAYS)
    hi = f.announced_date + timedelta(days=ANNOUNCE_SLACK_DAYS)
    flag = getattr(f, 'source_news_flag', None)
    rel = getattr(flag, 'news_release', None) if flag else None
    cands = []
    if rel is not None and lo <= rel.release_date <= hi and rel.body_status != 'rejected':
        cands.append(rel)
    cands += [r for r in (NewsRelease.objects.filter(company_id=f.company_id, release_date__gte=lo,
                                                     release_date__lte=hi)
                          .exclude(body_status='rejected').select_related('company'))
              if _FIN_WORDS.search(r.title or '') and (rel is None or r.id != rel.id)]
    cands.sort(key=lambda r: (abs((r.release_date - f.announced_date).days), r.id))
    return cands


# An "up to" counts only in a sentence about the offering (2026-12-11): the
# first draft's record held Founders Metals' closing (#402: "up to
# US$21,000,000 in contingent milestone payments" to the vendor) and Scout's
# strategic investment (#412: Agnico "may earn up to 70% ... by funding up to
# $60 million ... in exploration expenditures").
# Nor an option on top of a fixed round (Aztec's bought deal #416: "the
# Underwriter's option to purchase an additional 15% ... for additional gross
# proceeds of up to approximately C$835,200").
_NOT_THE_OFFERING = re.compile(r'milestone|\bearn(?:-in|s|ed)?\b|expenditure|royalt|contingent|consideration'
                               r'|over-allotment|(?:underwriter|agent)s?[\'’]?s?\s+option|additional gross proceeds',
                               re.I)
_OFFERING_WORDS = re.compile(r'placement|offering|offered|financing|bought deal|private|proceed|subscri', re.I)
# A sentence ends at its punctuation only: stored texts break lines inside
# sentences ("... at a price of $0.26 per FT Share, for total gross\nproceed
# of up to $2.0 Million.").
_SENTENCE_END = re.compile(r'(?<=[.!?])\s+(?=[A-Z(“"])')
# The round's own "up to", also when it says "approximately" (Kirkland Lake
# #551: "gross proceeds of up to approximately $5,000,000"; until 2026-12-11
# only its agents' option "up to $2,250,000" was read).
UP_TO_SENTENCE_RE = re.compile(r'\bup to (?:approximately |about )?(?:an aggregate of |aggregate gross proceeds of '
                               r'|gross proceeds of )?' + MONEY_RE, re.I)


def says_up_to(release) -> Optional[str]:
    """The "up to" words in the headline or the opening, or None: the first
    in a sentence that names the offering (`_OFFERING_WORDS`) and no other
    payment (`_NOT_THE_OFFERING`). The headline is a sentence of its own."""
    text = (release.title or '') + '.\n' + (release.full_text or '')[:2500]
    for m in UP_TO_SENTENCE_RE.finditer(text):
        start = max((e.end() for e in _SENTENCE_END.finditer(text, 0, m.start())), default=0)
        end_m = _SENTENCE_END.search(text, m.end())
        sentence = text[start:end_m.start() if end_m else len(text)]
        if _OFFERING_WORDS.search(sentence) and not _NOT_THE_OFFERING.search(sentence):
            return m.group(0)
    return None


def _up_to_release(f):
    for r in announcing_release(f):
        words = says_up_to(r)
        if words:
            return r, words
    return None, None


def _once(rounds):
    """A round on file twice (same company, announced day, amount and
    closing day) is counted once, the lower id kept."""
    seen, out = set(), []
    for f in sorted(rounds, key=lambda f: f.id):
        key = (f.company_id, f.announced_date, f.amount_raised_usd, f.closing_date)
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def _round_row(f, release=None, detail: str = '', verdict=None) -> dict:
    row = {
        'kind': 'financing',
        'id': f.id,
        'company_id': f.company_id,
        'company': f.company.name,
        'date': (f.closing_date or f.announced_date).isoformat(),
        'announced': f.announced_date.isoformat(),
        'title': release.title if release is not None else '',
        'url': (release.url if release is not None else '') or f.press_release_url or '',
    }
    if detail:
        row['detail'] = detail
    if verdict is not None:
        row['verdict'] = verdict
    return row


def first_announced(f):
    """The amount first announced: `original_amount`, else the earliest
    amendment's previous amount."""
    if f.original_amount:
        return f.original_amount
    first = min((a for a in f.amendments.all() if a.previous_amount),
                key=lambda a: (a.effective_date, a.id), default=None)
    return first.previous_amount if first else None


AT_SLACK = 0.005


def _place(ratio: float) -> str:
    if ratio < 1 - AT_SLACK:
        return 'below'
    if ratio > 1 + AT_SLACK:
        return 'above'
    return 'at'


def _pct(x: float) -> str:
    return f'{round(x * 100):d}%'


def _equity():
    from .models import Financing
    return (Financing.objects.filter(is_deleted=False, financing_type__in=Financing.EQUITY_TYPES)
            .select_related('company', 'source_news_flag__news_release')
            .prefetch_related('amendments'))


def up_to_figures(week_ending: date) -> Dict[str, Figure]:
    lo, hi = week_window(week_ending)
    week = []
    for f in _once(_equity().filter(announced_date__gte=lo, announced_date__lte=hi).exclude(status='cancelled')):
        rel, words = _up_to_release(f)
        if rel is not None:
            row = _round_row(f, rel, f'"{words}"')
            row['date'] = f.announced_date.isoformat()
            week.append(row)
    rlo, rhi = record_window(week_ending)
    record = []
    for f in _once(_equity().filter(status='closed', closing_date__gte=rlo, closing_date__lte=rhi)):
        rel, words = _up_to_release(f)
        base = first_announced(f) if rel is not None else None
        if rel is None or not base or not f.amount_raised_usd:
            continue
        ratio = float(f.amount_raised_usd) / float(base)
        place = _place(ratio)
        record.append(_round_row(
            f, rel,
            f'{_fmt_amount(base)} first announced, {_fmt_amount(f.amount_raised_usd)} closed ({_pct(ratio)})',
            place))
        record[-1]['ratio'] = round(ratio, 4)
    median = statistics.median([r['ratio'] for r in record]) if record else 0
    figs = {
        'week': _count(week, 'week'),
        'closed': _count(record, 'record'),
        'below': _count(record, 'record', 'below'),
        'at': _count(record, 'record', 'at'),
        'above': _count(record, 'record', 'above'),
        'median': Figure(round(median, 4), _pct(median), 'record'),
    }
    return figs, {'week': week, 'record': record}


def upsized_figures(week_ending: date) -> Dict[str, Figure]:
    from .models import FinancingAmendment
    lo, hi = week_window(week_ending)
    week, seen = [], set()
    for a in (FinancingAmendment.objects.filter(kind='upsize', effective_date__gte=lo, effective_date__lte=hi,
                                                financing__is_deleted=False)
              .select_related('financing__company', 'source_news_flag__news_release')
              .order_by('effective_date', 'id')):
        f = a.financing
        if f.id in seen:
            continue
        seen.add(f.id)
        rel = getattr(a.source_news_flag, 'news_release', None) if a.source_news_flag else None
        row = _round_row(f, rel, f'{_fmt_amount(a.previous_amount)} to {_fmt_amount(a.new_amount)}'
                         if a.previous_amount and a.new_amount else '')
        row['date'] = a.effective_date.isoformat()
        if not row['url']:
            row['url'] = a.press_release_url or ''
        week.append(row)
    rlo, rhi = record_window(week_ending)
    record = []
    for f in _once(_equity().filter(status='closed', closing_date__gte=rlo, closing_date__lte=rhi)):
        ups = sorted((a for a in f.amendments.all() if a.kind == 'upsize' and a.new_amount),
                     key=lambda a: (a.effective_date, a.id))
        if not ups or not f.amount_raised_usd:
            continue
        target = ups[-1].new_amount
        ratio = float(f.amount_raised_usd) / float(target)
        rel = getattr(ups[-1].source_news_flag, 'news_release', None) if ups[-1].source_news_flag else None
        row = _round_row(f, rel, f'upsized to {_fmt_amount(target)}, {_fmt_amount(f.amount_raised_usd)} '
                         f'closed ({_pct(ratio)})', ratio >= 1 - AT_SLACK)
        row['ratio'] = round(ratio, 4)
        record.append(row)
    figs = {
        'week': _count(week, 'week'),
        'closed': _count(record, 'record'),
        'at_or_above': _count(record, 'record', True),
        'below': _count(record, 'record', False),
    }
    return figs, {'week': week, 'record': record}


# ---------------------------------------------------------------------------
# The catalogue
# ---------------------------------------------------------------------------

@dataclass
class Practice:
    key: str
    phrase: str                          # as printed in the title, without quotes
    figures: Callable[[date], Tuple[Dict[str, Figure], Dict[str, List[dict]]]]
    paragraphs: Tuple[str, ...]          # fixed sentences with {figure} tokens
    closing: str
    x_line: str                          # the post's text before the link
    example: str                         # the default fictional example
    labels: Dict[str, str] = field(default_factory=dict)  # what each figure's rows are


HIGH_GRADE = re.compile(r'\bhigh[- ]grade\b', re.I)
DISTRICT_SCALE = re.compile(r'\bdistrict[- ]scale\b', re.I)
NEAR_SURFACE = re.compile(r'\bnear[- ]surface\b', re.I)

PRACTICES: Dict[str, Practice] = {p.key: p for p in (
    Practice(
        key='up_to', phrase='up to',
        figures=up_to_figures,
        paragraphs=(
            '{week} equity rounds announced in the past 7 days were for "up to" an amount.',
            'Of the {closed} "up to" rounds that closed in the past 90 days, {below} closed below the amount '
            'first announced, {at} at it and {above} above it. The median round closed at {median} of it.',
        ),
        closing='"Up to" is the size asked for on the day a round is announced. '
                'The closing release has the amount raised.',
        x_line='Phrase of the week: "up to". Of the {closed} "up to" rounds that closed in the past 90 days, '
               '{below} closed below the amount first announced, {at} at it and {above} above it.',
        example='Northern Bluff Resources announces "up to C$5,000,000" on a Monday. On Wednesday it upsizes '
                'to "up to C$6,500,000" on "strong demand". Three weeks later it closes C$6,180,000. All three '
                'releases are accurate. They describe different weeks.',
        labels={'week': 'equity rounds announced in the past 7 days for "up to" an amount',
                'closed': '"up to" rounds closed in the past 90 days',
                'below': 'closed below the amount first announced',
                'at': 'closed at the amount first announced',
                'above': 'closed above the amount first announced',
                'median': 'every closed round, with what it closed at against the amount first announced'},
    ),
    Practice(
        key='upsized', phrase='upsized',
        figures=upsized_figures,
        paragraphs=(
            '{week} equity rounds were upsized in the past 7 days.',
            'Of the {closed} upsized rounds that closed in the past 90 days, {at_or_above} closed at or above '
            'the upsized amount and {below} below it.',
        ),
        closing='An upsize raises the size on offer. The closing release says how much of it was sold.',
        x_line='Phrase of the week: "upsized". Of the {closed} upsized rounds that closed in the past 90 days, '
               '{at_or_above} closed at or above the upsized amount and {below} below it.',
        example='Northern Bluff Resources announces C$3,000,000 on a Tuesday. On Thursday, citing "strong '
                'investor demand", it raises the offering to C$4,500,000. The closing release, a month later, '
                'reports C$4,120,000. Each release is accurate on its day.',
        labels={'week': 'equity rounds upsized in the past 7 days',
                'closed': 'upsized rounds closed in the past 90 days',
                'at_or_above': 'closed at or above the upsized amount',
                'below': 'closed below the upsized amount'},
    ),
    Practice(
        key='high_grade', phrase='high-grade',
        figures=lambda w: word_practice_figures(HIGH_GRADE, 'high.grade', gives_grade, w, headline_only=True),
        paragraphs=(
            '{week} headlines from {week_companies} companies said "high-grade" in the past 7 days.',
            'Of the {record} headlines of the past 90 days that said it, {with} gave a grade in the '
            'headline itself.',
        ),
        closing='"High-grade" has no threshold of its own. The assay table gives the grade and the length '
                'it was measured over.',
        x_line='Phrase of the week: "high-grade". Of the {record} headlines of the past 90 days that said it, '
               '{with} gave a grade in the headline itself.',
        example='Northern Bluff Resources headlines "High-Grade Gold Intercepted at Bluff Creek". The table '
                'under it reports 41 metres of 0.42 g/t gold, including 0.6 metres of 9.1 g/t.',
        labels={'week': 'headlines of the past 7 days that said "high-grade"',
                'week_companies': 'the same headlines, from these companies',
                'record': 'headlines of the past 90 days that said it, each with the headline',
                'with': 'those that gave a grade in the headline itself'},
    ),
    Practice(
        key='district_scale', phrase='district-scale',
        figures=lambda w: word_practice_figures(DISTRICT_SCALE, 'district.scale', gives_size, w),
        paragraphs=(
            '{week} releases from {week_companies} companies said "district-scale" in the past 7 days.',
            'Of the {record} releases of the past 90 days that said it, {with} gave a size in the same '
            'sentence: an area, or kilometres of strike.',
        ),
        closing='"District-scale" names no size. The claim map does, in hectares.',
        x_line='Phrase of the week: "district-scale". Of the {record} releases of the past 90 days that said '
               'it, {with} gave a size in the same sentence.',
        example='Northern Bluff Resources describes "a district-scale land package" at Bluff Creek. Its claim '
                'map shows 4,400 hectares, and three of its six targets have been drilled.',
        labels={'week': 'releases of the past 7 days that said "district-scale"',
                'week_companies': 'the same releases, from these companies',
                'record': 'releases of the past 90 days that said it, each with the sentence that says it',
                'with': 'those that gave a size in the same sentence'},
    ),
    Practice(
        key='near_surface', phrase='near-surface',
        figures=lambda w: word_practice_figures(NEAR_SURFACE, 'near.surface', gives_depth, w),
        paragraphs=(
            '{week} releases from {week_companies} companies said "near-surface" in the past 7 days.',
            'Of the {record} releases of the past 90 days that said it, {with} gave a depth in the same '
            'sentence.',
        ),
        closing='"Near-surface" has no depth of its own. The drill table\'s "from" column gives one.',
        x_line='Phrase of the week: "near-surface". Of the {record} releases of the past 90 days that said '
               'it, {with} gave a depth in the same sentence.',
        example='Northern Bluff Resources reports "near-surface mineralization" at Bluff Creek. The table puts '
                'the interval from 38 to 52 metres down the hole.',
        labels={'week': 'releases of the past 7 days that said "near-surface"',
                'week_companies': 'the same releases, from these companies',
                'record': 'releases of the past 90 days that said it, each with the sentence that says it',
                'with': 'those that gave a depth in the same sentence'},
    ),
)}

_TOKEN = re.compile(r'\{(\w+)\}')


def title_of(practice: Practice) -> str:
    return f'Phrase of the week: "{practice.phrase}"'


# ---------------------------------------------------------------------------
# Running the queries
# ---------------------------------------------------------------------------

def run(practice_key: str, week_ending: date) -> dict:
    """The practice's saved queries for the week: {'figures': {key: {value,
    display, set, where?}}, 'sets': {'week': rows, 'record': rows}}."""
    figs, sets = PRACTICES[practice_key].figures(week_ending)
    return {'figures': {k: v.as_dict() for k, v in figs.items()}, 'sets': sets}


def figures_hash(result: dict) -> str:
    values = {k: v.get('value') for k, v in sorted((result.get('figures') or {}).items())}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def week_rows(result: dict) -> List[dict]:
    return (result.get('sets') or {}).get('week') or []


def record_rows(result: dict) -> List[dict]:
    return (result.get('sets') or {}).get('record') or []


def qualifies(result: dict) -> bool:
    rows = week_rows(result)
    return (len(rows) >= MIN_ROWS and len({r['company_id'] for r in rows}) >= MIN_COMPANIES
            and len(record_rows(result)) >= MIN_RECORD_ROWS)


def candidates(week_ending: date) -> List[dict]:
    """Every practice of the catalogue for the week: its counts, whether it
    qualifies, and when it was last published."""
    from .models import PhraseOfTheWeek
    last = {}
    for key, day in (PhraseOfTheWeek.objects.filter(status='published', week_ending__lt=week_ending)
                     .order_by('week_ending').values_list('practice', 'week_ending')):
        last[key] = day
    out = []
    for key, practice in PRACTICES.items():
        result = run(key, week_ending)
        rows = week_rows(result)
        out.append({
            'key': key,
            'phrase': practice.phrase,
            'week_rows': len(rows),
            'week_companies': len({r['company_id'] for r in rows}),
            'record_rows': len(record_rows(result)),
            'qualifies': qualifies(result),
            'last_published': last[key].isoformat() if key in last else None,
        })
    return out


def choose(week_ending: date, cands: Optional[List[dict]] = None) -> Optional[dict]:
    """The default practice: of those that qualify, the one published least
    recently (never first), the catalogue's order breaking a tie, so the
    column rotates. None when none qualifies."""
    cands = cands if cands is not None else candidates(week_ending)
    ok = [c for c in cands if c['qualifies']]
    if not ok:
        return None
    order = list(PRACTICES)
    return sorted(ok, key=lambda c: (c['last_published'] or '', order.index(c['key'])))[0]


# ---------------------------------------------------------------------------
# The guards on the example
# ---------------------------------------------------------------------------

_LEGAL_WORDS = frozenset('inc inc. corp corp. corporation ltd ltd. limited plc sa nv ag co co. company the'.split())
# A company whose name without its legal form is one of these words alone is
# not looked for: "Gold Corp" would match every example about gold.
_GENERIC_WORDS = frozenset('''gold silver copper lithium uranium nickel zinc cobalt graphite metals metal mining
minerals mineral resources resource energy exploration explorations ventures capital north south east west
northern southern eastern western global american canadian pacific atlantic royal first new great international
'''.split())


# Words a company's name ends on that say what it does, not who it is:
# "Kestrel Ridge Mining Corp" is also looked for as "Kestrel Ridge".
_TRADE_WORDS = frozenset('''mining mines minerals mineral metals metal resources resource gold silver copper
exploration explorations ventures capital energy uranium lithium nickel group holdings discoveries development
royalties royalty materials'''.split())


def _core_names(name: str) -> List[str]:
    """The name without its legal form, and without the trade words it ends
    on; a core of one generic word, or under four letters, is left out."""
    words = [w for w in re.split(r'\s+', (name or '').strip()) if w]
    while words and words[-1].lower().strip(',') in _LEGAL_WORDS:
        words.pop()
    while words and words[0].lower() == 'the':
        words.pop(0)
    cores = [' '.join(words).strip(' ,.')]
    while len(words) > 1 and words[-1].lower().strip(',.') in _TRADE_WORDS:
        words.pop()
        cores.append(' '.join(words).strip(' ,.'))
    out = []
    for core in dict.fromkeys(cores):
        if len(core) < 4:
            continue
        if ' ' not in core and core.lower() in _GENERIC_WORDS:
            continue
        out.append(core)
    return out


def company_names() -> List[Tuple[int, str]]:
    from .models import Company
    out = []
    for cid, name, legal, former in Company.objects.values_list('id', 'name', 'legal_name', 'former_names'):
        for n in (name, legal, *[x for x in (former or '').splitlines()]):
            out.extend((cid, core) for core in _core_names(n or ''))
    return out


def person_names() -> List[str]:
    from .models import CompanyPerson
    return sorted({n.strip() for n in CompanyPerson.objects.values_list('full_name', flat=True)
                   if n and len(n.split()) >= 2})


def example_problems(text: str, companies: Optional[Iterable[Tuple[int, str]]] = None,
                     people: Optional[Iterable[str]] = None) -> List[str]:
    """What the example may not do: be empty, or name a company on file or a
    person on the management table (matched as whole words, case as written)."""
    text = (text or '').strip()
    if not text:
        return ['The example is empty.']
    problems = []
    companies = companies if companies is not None else company_names()
    people = people if people is not None else person_names()
    named = sorted({core for _cid, core in companies
                    if re.search(r'(?<![\w-])' + re.escape(core) + r'(?![\w-])', text)})
    if named:
        problems.append('Names a company on file: ' + ', '.join(named[:5]) + '.')
    who = sorted({p for p in people if re.search(r'(?<![\w-])' + re.escape(p) + r'(?![\w-])', text)})
    if who:
        problems.append('Names a person on a management table: ' + ', '.join(who[:5]) + '.')
    return problems


def guards(entry, practice_key: Optional[str] = None, figures: Optional[dict] = None) -> List[dict]:
    """The checks shown to the editor; any `blocks` stops Publish."""
    key = practice_key or entry.practice
    practice = PRACTICES.get(key)
    figures = figures if figures is not None else (entry.figures or {})
    out = []
    if practice is None:
        return [{'code': 'practice', 'ok': False, 'blocks': True, 'label': f'Unknown practice {key!r}.'}]
    rows = week_rows(figures)
    n, c = len(rows), len({r['company_id'] for r in rows})
    out.append({'code': 'three_companies', 'ok': n >= MIN_ROWS and c >= MIN_COMPANIES, 'blocks': True,
                'label': f'In the past 7 days: {n} rows from {c} companies (at least {MIN_ROWS} from '
                         f'{MIN_COMPANIES} needed).'})
    rec = len(record_rows(figures))
    out.append({'code': 'record', 'ok': rec >= MIN_RECORD_ROWS, 'blocks': True,
                'label': f'The record figure counts {rec} rows (at least {MIN_RECORD_ROWS} needed).'})
    problems = example_problems(entry.example)
    out.append({'code': 'example', 'ok': not problems, 'blocks': True,
                'label': ' '.join(problems) if problems else
                'The example names no company on file and no person on a management table.'})
    out.append({'code': 'no_company', 'ok': True, 'blocks': False,
                'label': 'No real company is named in the entry, so the halt, insolvency, litigation and '
                         'Core Shack exclusions have nothing to act on.'})
    return out


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _segments(template: str, figures: Dict[str, dict]) -> List[dict]:
    """`figures` is the result's {key: {value, display, ...}}."""
    out, pos = [], 0
    for m in _TOKEN.finditer(template):
        if m.start() > pos:
            out.append({'text': template[pos:m.start()]})
        key = m.group(1)
        out.append({'text': str((figures.get(key) or {}).get('display', '?')), 'figure': key})
        pos = m.end()
    if pos < len(template):
        out.append({'text': template[pos:]})
    return out


def render(practice_key: str, result: dict, example: str) -> dict:
    practice = PRACTICES[practice_key]
    figures = result.get('figures') or {}
    paragraphs = [_segments(p, figures) for p in practice.paragraphs]
    used = [s['figure'] for p in paragraphs for s in p if s.get('figure')]
    return {
        'title': title_of(practice),
        'phrase': practice.phrase,
        'paragraphs': paragraphs,
        'example_label': EXAMPLE_LABEL,
        'example': (example or '').strip(),
        'closing': practice.closing,
        # Each figure written, with how many rows stand behind it.
        'figures': {k: {'display': figures[k].get('display'), 'rows': len(rows_of(result, k)),
                        'label': practice.labels.get(k, '')}
                    for k in dict.fromkeys(used) if k in figures},
    }


def plain_text(rendered: dict) -> str:
    parts = [''.join(s['text'] for s in p) for p in rendered.get('paragraphs') or []]
    if rendered.get('example'):
        parts.append(f"{rendered.get('example_label', EXAMPLE_LABEL)} {rendered['example']}")
    if rendered.get('closing'):
        parts.append(rendered['closing'])
    return '\n\n'.join(parts)


def page_url(week_ending: date, utm: str = '') -> str:
    url = f'{SITE}/phrase-of-the-week/{week_ending.isoformat()}'
    return f'{url}?{utm}' if utm else url


# ---------------------------------------------------------------------------
# Draft, publish, withdraw
# ---------------------------------------------------------------------------

class FiguresChanged(Exception):
    """A figure moved since the editor read it."""


class Blocked(Exception):
    def __init__(self, problems: List[str]):
        super().__init__(' '.join(problems))
        self.problems = problems


def _store_figures(entry, figures: dict) -> None:
    entry.figures = figures
    entry.figures_hash = figures_hash(figures)
    entry.figures_at = timezone.now()


def make_draft(week_ending: date, practice_key: Optional[str] = None):
    """The week's draft: made, or re-run when it is still a draft. With no
    practice given, the default choice (`choose`); None when none qualifies.
    A published entry is returned untouched."""
    from .models import PhraseOfTheWeek
    entry = PhraseOfTheWeek.objects.filter(week_ending=week_ending).first()
    if entry is not None and entry.status == 'published':
        return entry
    if practice_key is None:
        if entry is not None and entry.practice in PRACTICES:
            practice_key = entry.practice
        else:
            chosen = choose(week_ending)
            if chosen is None:
                return None
            practice_key = chosen['key']
    if practice_key not in PRACTICES:
        raise ValueError(f'unknown practice {practice_key!r}')
    figures = run(practice_key, week_ending)
    if entry is None:
        entry = PhraseOfTheWeek(week_ending=week_ending)
    changed_practice = entry.practice != practice_key
    entry.practice = practice_key
    entry.status = 'draft'
    if changed_practice or not entry.example:
        entry.example = PRACTICES[practice_key].example
    _store_figures(entry, figures)
    entry.save()
    return entry


def publish(entry, seen_hash: str, user=None):
    """Run the saved queries again and publish, the editor's click only.
    FiguresChanged when a figure moved since the editor read `seen_hash`
    (the new figures are stored for the editor to read); Blocked when a
    guard fails."""
    from .models import PhraseOfTheWeek
    # The refusals are raised after the block: raised inside it, they would
    # roll back the new figures the editor is to read (found by its test).
    refusal = None
    with transaction.atomic():
        entry = PhraseOfTheWeek.objects.select_for_update().get(pk=entry.pk)
        if entry.status == 'published':
            return entry
        figures = run(entry.practice, entry.week_ending)
        _store_figures(entry, figures)
        if entry.figures_hash != (seen_hash or ''):
            refusal = FiguresChanged()
        else:
            problems = [g['label'] for g in guards(entry, figures=figures) if g['blocks'] and not g['ok']]
            if problems:
                refusal = Blocked(problems)
        if refusal is not None:
            entry.save(update_fields=['figures', 'figures_hash', 'figures_at', 'updated_at'])
        else:
            entry.rendered = render(entry.practice, figures, entry.example)
            entry.status = 'published'
            entry.published_at = timezone.now()
            entry.published_by = user if getattr(user, 'pk', None) else None
            entry.save()
    if refusal is not None:
        raise refusal
    bump_cache()
    return entry


def withdraw(entry):
    entry.status = 'withdrawn'
    entry.save(update_fields=['status', 'updated_at'])
    bump_cache()
    return entry


def add_correction(entry, text: str, user=None):
    from .models import PhraseCorrection
    text = (text or '').strip()
    if not text:
        raise ValueError('empty correction')
    c = PhraseCorrection.objects.create(entry=entry, text=text,
                                        created_by=user if getattr(user, 'pk', None) else None)
    bump_cache()
    return c


# ---------------------------------------------------------------------------
# Cache for the public endpoints
# ---------------------------------------------------------------------------

CACHE_VERSION_KEY = 'phrase_week:version'


def cache_version() -> int:
    from django.core.cache import cache
    try:
        return int(cache.get(CACHE_VERSION_KEY) or 1)
    except Exception:  # noqa: BLE001
        return 1


def bump_cache() -> None:
    from django.core.cache import cache
    try:
        cache.set(CACHE_VERSION_KEY, cache_version() + 1, None)
    except Exception:  # noqa: BLE001
        logger.warning('[PHRASE] cache bump failed')


def public_entry(entry) -> dict:
    rendered = entry.rendered or {}
    return {
        'week_ending': entry.week_ending.isoformat(),
        'practice': entry.practice,
        'published_at': entry.published_at.isoformat() if entry.published_at else None,
        **rendered,
        'corrections': [{'date': timezone.localtime(c.created_at).date().isoformat(), 'text': c.text}
                        for c in entry.corrections.all()],
    }


def published(week_ending: date):
    from .models import PhraseOfTheWeek
    return (PhraseOfTheWeek.objects.filter(week_ending=week_ending, status='published')
            .prefetch_related('corrections').first())


# ---------------------------------------------------------------------------
# The Snapshot's email and the Friday post
# ---------------------------------------------------------------------------

def email_block_html(week_ending) -> str:
    """The week's published entry for the Friday email, its figures linked
    to their rows on the entry's page. '' when none is published."""
    from html import escape
    if isinstance(week_ending, str):
        week_ending = date.fromisoformat(week_ending[:10])
    entry = published(week_ending)
    if entry is None or not entry.rendered:
        return ''
    r = entry.rendered
    base = page_url(week_ending)
    paras = []
    for p in r.get('paragraphs') or []:
        html = ''
        for s in p:
            if s.get('figure'):
                html += (f'<a href="{escape(base)}?{EMAIL_UTM}#rows-{escape(s["figure"])}" '
                         f'style="color:#8a6508;font-weight:700;">{escape(s["text"])}</a>')
            else:
                html += escape(s['text'])
        paras.append(html)
    if r.get('example'):
        paras.append(f'<em>{escape(r.get("example_label", EXAMPLE_LABEL))}</em> {escape(r["example"])}')
    if r.get('closing'):
        paras.append(escape(r['closing']))
    body = ''.join(f'<div style="font-size:13px;line-height:1.5;color:#1a1a1a;margin-top:6px;">{p}</div>'
                   for p in paras)
    corrections = ''.join(
        f'<div style="font-size:11px;color:#666666;margin-top:6px;">Correction, {escape(c.created_at.date().isoformat())}: '
        f'{escape(c.text)}</div>' for c in entry.corrections.all())
    return (
        '<div style="background:#ffffff;border:1px solid #e6d9b8;border-left:3px solid #b8860b;'
        'padding:9px 11px;margin:10px 0 6px 0;font-family:Helvetica,Arial,sans-serif;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;'
        f'color:#8a6508;">{escape(r.get("title", ""))}</div>'
        f'{body}{corrections}'
        f'<div style="font-size:11px;color:#666666;margin-top:6px;">Each figure opens the rows behind it: '
        f'<a href="{escape(base)}?{EMAIL_UTM}" style="color:#555;">{escape(base.replace("https://", ""))}</a></div>'
        '</div>'
    )


X_LINK_CHARS = 23
X_MAX = 280


def x_text(entry) -> str:
    practice = PRACTICES[entry.practice]
    figures = (entry.figures or {}).get('figures') or {}
    line = _TOKEN.sub(lambda m: str((figures.get(m.group(1)) or {}).get('display', '?')), practice.x_line)
    url = page_url(entry.week_ending, X_UTM)
    text = f'{line} The rows: {url}'
    if len(text) - len(url) + X_LINK_CHARS > X_MAX:
        text = f'{title_of(practice)}. The rows: {url}'
    return text


def post_to_x(entry, reply_to: str = ''):
    """Post the entry once (as a reply to the Friday post when its id is
    given). Returns the post id; the id is written under a row lock, so two
    callers cannot post twice."""
    from .models import PhraseOfTheWeek
    from .social import x_client
    with transaction.atomic():
        entry = PhraseOfTheWeek.objects.select_for_update().get(pk=entry.pk)
        if entry.status != 'published':
            raise ValueError('only a published entry is posted')
        if entry.x_post_id:
            return entry.x_post_id
        data = x_client.post_to_x(x_text(entry), reply_to=reply_to or None)
        entry.x_post_id = str(data.get('id') or '')
        entry.x_posted_at = timezone.now()
        entry.save(update_fields=['x_post_id', 'x_posted_at', 'updated_at'])
    return entry.x_post_id


def post_reply_to_weekly(week_ending: date, weekly_post_id: str) -> Optional[str]:
    """Called after the Friday post: the week's published entry goes under it
    as a reply. Never raises (the weekly post has gone either way)."""
    try:
        entry = published(week_ending)
        if entry is None or entry.x_post_id:
            return None
        return post_to_x(entry, reply_to=weekly_post_id)
    except Exception as e:  # noqa: BLE001
        logger.error('[PHRASE] reply to the Friday post failed for %s: %s', week_ending, e)
        return None
