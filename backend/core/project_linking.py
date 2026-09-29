"""
Link a news release to one of its company's projects by name.

`NewsRelease.project` had never been set on any row (0 of 1,900 releases in
the 90 days to 2026-09-22), although 31% of releases name a project in their
title or summary. Everything that wants to group news by project — the
weekly report's drill board, the project pages, the release archive — was
stuck at the company level for want of this one deterministic match.

Rules, in order:
  1. A match must be a whole-word occurrence of the project's *stem* — the
     name with a trailing generic word (project, property, mine, deposit,
     claims, prospect) removed — or of its *core* (below), and must be at
     least four characters. "Gold Project" stems to "gold" and is skipped as
     generic. Matching ignores case and accents ("Salamón" = "Salamon").
  2. The core also drops parentheticals, anything after " - ", a comma or a
     colon, a leading "The", and trailing commodity words, so "Fenn-Gib Gold
     Project" is found in "Fenn-Gib drilling" and "Parbec Gold Deposit" in
     the French "GISEMENT D'OR PARBEC". The stem-only matcher left 122+
     releases like these unlinked.
  3. A stem that is part of the company's own name ("Gunnison" at Gunnison
     Copper, "Troilus" at Troilus Mining) counts only when the text names the
     project explicitly — "Gunnison Project", "Omai Gold Project", and "the
     Spanish Mountain Gold Project" at Spanish Mountain Gold Ltd. Otherwise
     the company's name in a headline was enough: on 2026-09-28, 470 releases
     at 14 such companies were linked that way, "Gunnison Copper Reports Q2"
     included.
  4. Title matches win over summary matches, and a summary is used only for
     technical releases (drill results, resource updates, studies). Summary
     hits on other releases were wrong 3 times in 5: a CFO appointment linked
     to Antino, an annual report to Tiros, a bid for Salamón to Cármenes.
  5. A match wholly inside a longer match is dropped (so "Lucy North" beats
     "Lucy"). Two projects left standing is ambiguous and returns None — the
     old longest-stem rule linked Renforth's "Victoria ... and Parbec"
     update to Victoria alone. Rows matching the same words (duplicate rows)
     are not ambiguous: the row spelled as written (accents included) wins,
     then a stem match over a core-only one, then the lowest id.

The only live consumer of the link is a label on the public weekly report,
and a missing label is invisible while a wrong one is a published error, so
every doubtful case returns None.

Pure functions; no database access. Used at storage time by
`mcp_servers/news_release_storage.py` and the two scrape paths in
`core/tasks.py`, and in bulk by `manage.py link_release_projects`. Rule 3
needs `company_name` and rule 4's summary step needs `release_type`; a caller
that omits them gets no company guard and no summary matching — so a caller
without `company_name` still writes "Gunnison Copper Reports Q2" links.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from typing import Iterable

_GENERIC_TAIL = re.compile(
    r"\s+(project|property|properties|mine|deposit|claims?|prospect|projects?)$",
    re.IGNORECASE,
)
# Stems that would match far too much on their own.
_GENERIC_STEMS = frozenset({
    'gold', 'silver', 'copper', 'nickel', 'lithium', 'uranium', 'zinc',
    'cobalt', 'graphite', 'platinum', 'palladium', 'main', 'north', 'south',
    'east', 'west', 'central', 'new', 'flagship', 'exploration', 'mining',
    'mineral', 'minerals', 'resources', 'metals', 'corp', 'district',
})
MIN_STEM_LEN = 4


def project_stem(name: str) -> str | None:
    """Return the lower-cased matchable stem of a project name, or None."""
    stem = _GENERIC_TAIL.sub('', (name or '').strip()).strip().lower()
    if len(stem) < MIN_STEM_LEN or stem in _GENERIC_STEMS:
        return None
    return stem


def _find(stem: str, text: str) -> bool:
    return re.search(r'(?<![A-Za-z0-9])' + re.escape(stem) + r'(?![A-Za-z0-9])', text) is not None


# Release types whose summary may place a release on a project (rule 4).
TECHNICAL_RELEASE_TYPES = frozenset({'drill_results', 'resource_update', 'study_results'})

_COMMODITY = (
    r'(?:gold|silver|copper|nickel|cobalt|zinc|lead|lithium|uranium|tungsten|tin|'
    r'graphite|vanadium|antimony|molybdenum|platinum|palladium|pgms?|pges?|'
    r'rare[ -]earths?|rees?|titanium|manganese|iron ore|iron|polymetallic|'
    r'base metals?|precious metals?|sulphides?|sulfides?)'
)
# "Gold-Silver", "Silver-Lead-Zinc", "Titanium-Rare Earths".
_COMMODITIES = _COMMODITY + r'(?:\s*[-/&]\s*' + _COMMODITY + r')*'
_TAIL_WORD = (
    r'(?:projects?|property|properties|mines?|deposits?|claims?|prospects?|'
    r'district|complex|occurrences?|discovery)'
)
_CORE_TAIL = re.compile(r'\s+(?:' + _TAIL_WORD + '|' + _COMMODITIES + r')$')
# A core that is only a place names a region, not a project: "Nevada Gold
# Projects" and "Canadian Projects" are rows in the table.
_REGION_STEMS = frozenset({
    'canada', 'canadian', 'quebec', 'ontario', 'yukon', 'nunavut', 'labrador',
    'newfoundland', 'manitoba', 'saskatchewan', 'alberta', 'british columbia',
    'nevada', 'arizona', 'alaska', 'idaho', 'utah', 'colorado', 'montana',
    'wyoming', 'new mexico', 'texas', 'mexico', 'mexican', 'peru', 'chile',
    'argentina', 'brazil', 'colombia', 'ecuador', 'guatemala', 'finland',
    'sweden', 'norway', 'greenland', 'australia', 'ghana', 'mali', 'guyana',
    'usa', 'united states', 'america', 'north america', 'south america',
    'africa', 'west africa', 'europe',
})
_LEGAL_SUFFIX = re.compile(
    r'[\s,.]+(?:corp(?:oration)?|inc(?:orporated)?|ltd|limited|plc|llc|co|company|'
    r's\.?a|n\.?l|ag)\.?$'
)


def _fold(text: str) -> str:
    """Lower-case and strip accents, so 'Salamón' and 'SALAMON' compare equal."""
    decomposed = unicodedata.normalize('NFKD', text or '')
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def project_core_stem(name: str) -> str | None:
    """The name reduced to its identifying words (rule 2), or None."""
    text = _fold(name)
    text = re.sub(r'\([^)]*\)', ' ', text)
    text = re.split(r'\s[-–—]\s|[,:;]', text)[0]
    text = re.sub(r'\s+', ' ', text).strip()
    text = re.sub(r'^the\s+', '', text)
    previous = None
    while text != previous:
        previous = text
        text = _CORE_TAIL.sub('', text).strip()
    if len(text) < MIN_STEM_LEN or text in _GENERIC_STEMS or text in _REGION_STEMS:
        return None
    return text


@functools.lru_cache(maxsize=8192)
def _variants(name: str) -> tuple[tuple[str, bool], ...]:
    """((text, is_stem), ...) — the stem and, when it differs, the core."""
    out = []
    stem = project_stem(name)
    if stem:
        stem = _fold(stem)
        if stem not in _REGION_STEMS:
            out.append((stem, True))
    core = project_core_stem(name)
    if core and all(core != v for v, _ in out):
        out.append((core, False))
    return tuple(out)


@functools.lru_cache(maxsize=8192)
def _pattern(variant: str, explicit: bool) -> re.Pattern:
    body = r'(?<![a-z0-9])' + re.escape(variant)
    if explicit:
        # Rule 3: "gunnison" must read "Gunnison Project" / "Gunnison Copper
        # Project", with at most two commodity words before the generic word.
        body += r'(?:\s+' + _COMMODITIES + r'){0,2}\s+' + _TAIL_WORD
    return re.compile(body + r'(?![a-z0-9])')


def _company_phrase(company_name: str) -> str:
    """The company's name without its legal suffix, folded."""
    text = _fold(company_name).strip()
    previous = None
    while text != previous:
        previous = text
        text = _LEGAL_SUFFIX.sub('', text).strip()
    return text


def _blank_company(text: str, phrase: str) -> str:
    """Blank the company's own name out of `text`, keeping offsets.

    "Omai Gold Mines Corp." would otherwise read as an explicit "Omai ...
    Mines" mention of the Omai Property.

    An occurrence followed by a generic project word is left alone: there the
    name is the project's ("the Spanish Mountain Gold Project" at Spanish
    Mountain Gold Ltd., "the Dakota Gold Project" at Dakota Gold Corp.).
    Blanking those too meant a project named after its company could never
    match, even when a title named it in full.
    """
    if not phrase:
        return text
    pattern = (
        r'(?<![a-z0-9])' + re.escape(phrase) + r'(?![a-z0-9])'
        r'(?!(?:\s+' + _COMMODITIES + r'){0,2}\s+' + _TAIL_WORD + r'(?![a-z0-9]))'
    )
    return re.sub(pattern, lambda m: ' ' * len(m.group(0)), text)


def _hits(candidates, text: str, raw: str, company: str) -> dict:
    """{project_id: (spans, matched_via_stem, stem_found_with_accents)}.

    `text` is folded with the company blanked out; `raw` is only lower-cased,
    for the accent-exact tiebreak.
    """
    hits = {}
    for pid, name, variants in candidates:
        spans, via_stem = set(), False
        for variant, is_stem in variants:
            explicit = bool(company) and _pattern(variant, False).search(company) is not None
            found = [m.span() for m in _pattern(variant, explicit).finditer(text)]
            if found:
                spans.update(found)
                via_stem = via_stem or is_stem
        if spans:
            stem = project_stem(name)
            hits[pid] = (frozenset(spans), via_stem, bool(stem) and _find(stem, raw))
    return hits


def _resolve(hits: dict) -> int | None:
    """Rule 5: drop matches inside longer ones; anything left over two ways is ambiguous."""
    if not hits:
        return None

    def inside_longer(span, pid):
        a, b = span
        return any(
            s <= a and b <= e and (e - s) > (b - a)
            for other, (spans, *_) in hits.items() if other != pid
            for s, e in spans
        )

    kept = [pid for pid, (spans, *_) in hits.items()
            if not all(inside_longer(span, pid) for span in spans)]
    if len({hits[pid][0] for pid in kept}) != 1:
        return None
    # Same words matched by several rows: duplicates of one asset, not a tie.
    # The row spelled as written wins ("Santo Tomás" over "Santo Tomas" — the
    # accentless twin carries the wrong country and commodity), then a stem
    # match over a core-only one, then the lowest id.
    return min(kept, key=lambda pid: (not hits[pid][2], not hits[pid][1], pid))


def match_project(
    projects: Iterable[tuple[int, str]],
    title: str,
    summary: str = '',
    *,
    company_name: str = '',
    release_type: str | None = None,
) -> int | None:
    """
    projects: iterable of (project_id, project_name) for ONE company.
    company_name: that company's name (rule 3). release_type: the release's
    type; the summary is consulted only for TECHNICAL_RELEASE_TYPES (rule 4).
    Returns the id of the project the release is about, or None.
    """
    candidates = []
    for pid, name in projects:
        variants = _variants(name or '')
        if variants:
            candidates.append((pid, name, variants))
    if not candidates:
        return None

    company = _fold(company_name)
    phrase = _company_phrase(company_name)

    def hits_in(text):
        return _hits(candidates, _blank_company(_fold(text), phrase),
                     (text or '').lower(), company)

    title_hits = hits_in(title)
    if title_hits:
        return _resolve(title_hits)

    if release_type not in TECHNICAL_RELEASE_TYPES:
        return None
    return _resolve(hits_in(summary))
