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

  6. A project also matches on its `Project.aliases` (b105): "El Domo" is
     Curipamba, "IBW" is Iberian Belt West. An alias goes through rules 1-5
     exactly like the name, with two differences. A curated alias whose stem
     is three characters counts ("IBW", "PAK Deposit"; a name needs four),
     and one whose stem is shorter still counts as its whole phrase ("K2
     Deposit", "JD Project"; a bare "JD" does not), because someone wrote it
     down for this company on purpose. And an alias used as a place does not
     count: "... the Auld Creek Project in Reefton, New Zealand" and "...
     Boundary Zone, Macmillan Pass" ("in <alias>", or "<alias>" between a
     comma and a comma or the end, with no project word after it). An alias
     is often the town, pass or camp a project is known by, and there the
     headline names the place. The project words are the report hunter's
     (`PROJECT_WORDS`: project, property, mine, deposit, claims, zone,
     goldfield), not rule 3's tail words: "in Reefton Prospect" and "in
     Macmillan Pass District" name the place, as they do for the hunter.

Words are matched across any run of separators — spaces, hyphens, en
dashes, periods and apostrophes of either kind — so "St. Robert" is found
in "St Robert", "Kazhiba Main" in "Kazhiba-Main" and "Carey's" in
"Carey’s" (review 3, D5: a literal pattern lost each of those).

This module is the one alias rule. The report hunter matches aliases in
flag headlines through `alias_spans` (review finding 9, 2026-09-29: it had
its own rule, with a whole-alias rejection when the alias sat in the
company's name and no region filter, so the two could pick different
projects for one headline). The hunter's generic-word list is part of
`_GENERIC_STEMS` below, and rule 6's place check is `is_place_mention`,
which the hunter applies to stored names too (review 3, S7: the hunter's
names and its aliases went through two different place checks, so "in
Macmillan Pass District" was a place for one and a project for the other).
How each resolves several matched projects still differs on purpose: the
hunter needs one project to hunt for and keeps the longest match, this
module returns None (rule 5).

The only live consumer of the link is a label on the public weekly report,
and a missing label is invisible while a wrong one is a published error, so
every doubtful case returns None.

Pure functions with one exception: rows passed as (id, name) have their
aliases looked up in a process-wide map of the few aliased projects, loaded
at most every ALIAS_CACHE_SECONDS and dropped whenever a Project is saved in
this process. The callers (`mcp_servers/news_release_storage.py`, the two
scrape paths in `core/tasks.py`, `manage.py link_release_projects`) build
their rows as values_list('id', 'name'); the lookup lets aliases apply there
without each caller changing. Rows passed as (id, name, aliases) skip it.
Rule 3 needs `company_name` and rule 4's summary step needs `release_type`; a
caller that omits them gets no company guard and no summary matching — so a
caller without `company_name` still writes "Gunnison Copper Reports Q2" links.
"""

from __future__ import annotations

import functools
import logging
import re
import time
import unicodedata
from typing import Iterable

logger = logging.getLogger(__name__)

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
    # The report hunter's generic names (review finding 9), so one list
    # decides for both which aliases identify nothing. On production names
    # these only drop two cores, VR Resources' 'critical metals' and 'precious
    # metals', which would have linked any VR release using those words.
    'lead', 'antimony', 'molybdenum', 'moly', 'iron', 'tin', 'tungsten',
    'potash', 'phosphate', 'coal', 'diamond', 'diamonds', 'rare earth',
    'rare earths', 'precious metals', 'base metals', 'critical minerals',
    'critical metals', 'polymetallic', 'project', 'projects', 'property',
    'properties', 'mine', 'mines', 'deposit', 'deposits', 'claims',
    'concession', 'target', 'targets', 'land package', 'portfolio', 'upper',
    'lower',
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


def strip_accents(text: str, lower: bool = False) -> str:
    """
    Accents removed: 'Anzá' -> 'Anza'; lower=True also lower-cases. The one
    folding helper for project names, aliases and headlines (the hunter and
    claude_validator import it rather than carrying their own copies).
    """
    decomposed = unicodedata.normalize('NFKD', text or '')
    plain = ''.join(ch for ch in decomposed if not unicodedata.combining(ch))
    return plain.lower() if lower else plain


def _fold(text: str) -> str:
    """Lower-case and strip accents, so 'Salamón' and 'SALAMON' compare equal."""
    return strip_accents(text, lower=True)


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


MIN_ALIAS_LEN = 3


@functools.lru_cache(maxsize=4096)
def _alias_variants(alias: str) -> tuple[tuple[str, bool], ...]:
    """Rule 6: an alias's variants, as for a name, plus a 3-character stem
    ("IBW", "PAK Deposit" -> "pak"), which the name rules drop as too short,
    and the whole phrase for a shorter stem with a tail ("K2 Deposit")."""
    out = _variants(alias)
    if out:
        return out
    whole = re.sub(r'\s+', ' ', _fold((alias or '').strip())).strip()
    short = _GENERIC_TAIL.sub('', whole).strip()
    if short in _GENERIC_STEMS or short in _REGION_STEMS or not re.search(r'[a-z0-9]', short):
        return ()
    # Only an alias the name rules dropped for length gets the shorter
    # minimum. The whole folded alias used to stand in for any alias without
    # variants, so "Silver Project" -- a name merge_duplicate_projects now
    # carries into aliases (review finding 3) -- would have matched inside
    # "Keno Silver Project" in every headline.
    if MIN_ALIAS_LEN <= len(short) < MIN_STEM_LEN:
        return ((short, True),)
    # A stem of one or two characters is nothing on its own ("JD" is in
    # "JD Holdings"), but with its tail it is a phrase no headline writes by
    # accident (review 3, B2: "K2 Deposit" and "JD Project" matched as their
    # whole phrase until the rule above dropped them with "Silver Project").
    if len(short) < MIN_ALIAS_LEN and short != whole:
        return ((whole, True),)
    return ()


# ---------------------------------------------------------------------------
# Stored aliases (rule 6)
# ---------------------------------------------------------------------------

# Aliases are few (a dozen rows when b105 was written) and change only through
# upsert_project_rows, so one query every five minutes per process covers the
# nightly link_release_projects run over thousands of releases at no cost; a
# Celery worker sees a new alias within five minutes.
ALIAS_CACHE_SECONDS = 300
_alias_cache: dict = {'loaded_at': None, 'rows': {}}


def clear_alias_cache(**_kwargs) -> None:
    """Forget the loaded aliases; the next lookup reads them again."""
    _alias_cache['loaded_at'] = None
    _alias_cache['rows'] = {}


def aliased_projects() -> dict[int, tuple[int, str, tuple[str, ...]]]:
    """{project_id: (company_id, name, aliases)} for every project with aliases.

    A failed read returns {} and is not cached, so matching degrades to names
    only rather than failing a release's storage.
    """
    loaded_at = _alias_cache['loaded_at']
    if loaded_at is not None and time.monotonic() - loaded_at < ALIAS_CACHE_SECONDS:
        return _alias_cache['rows']
    try:
        from core.models import Project
        rows = {}
        for pid, cid, name, aliases in (Project.objects.exclude(aliases=[])
                                        .values_list('id', 'company_id', 'name', 'aliases')):
            cleaned = tuple(a.strip() for a in (aliases or []) if isinstance(a, str) and a.strip())
            if cleaned:
                rows[pid] = (cid, name, cleaned)
    except Exception as exc:  # no database (a SimpleTestCase), or it is down
        logger.debug("project aliases unavailable: %s", exc)
        return {}
    _alias_cache['rows'] = rows
    _alias_cache['loaded_at'] = time.monotonic()
    return rows


def aliases_by_name(company_id) -> dict[str, tuple[str, ...]]:
    """{project name: aliases} for one company's aliased projects."""
    return {name: aliases for cid, name, aliases in aliased_projects().values()
            if cid == company_id}


def _connect_cache_invalidation() -> None:
    # A save in this process (upsert_project_rows, the admin, a test) is seen
    # at once; other processes wait out ALIAS_CACHE_SECONDS.
    from django.db.models.signals import post_delete, post_save
    post_save.connect(clear_alias_cache, sender='core.Project',
                      dispatch_uid='project_linking_alias_cache_save')
    post_delete.connect(clear_alias_cache, sender='core.Project',
                        dispatch_uid='project_linking_alias_cache_delete')


try:
    _connect_cache_invalidation()
except Exception:  # Django not configured: pure use, no stored aliases
    pass


# A run of the characters that separate the words of a name: a headline
# writes "Kazhiba-Main", "St Robert" and "Carey’s" for the stored "Kazhiba
# Main", "St. Robert" and "Carey's". NFKD folding leaves the curly apostrophe
# and the en dash alone, so both are listed.
_SEPARATOR = re.compile('[\\s.\'’\\-–]+')


@functools.lru_cache(maxsize=8192)
def _pattern(variant: str, explicit: bool) -> re.Pattern:
    tokens = [re.escape(t) for t in _SEPARATOR.split(variant) if t]
    if not tokens:
        return re.compile(r'(?!)')     # nothing but separators matches nothing
    body = r'(?<![a-z0-9])' + _SEPARATOR.pattern.join(tokens)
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


# ---------------------------------------------------------------------------
# The place rule (rule 6), shared with the report hunter
# ---------------------------------------------------------------------------

# Commodity and deposit-style words that may run between a name and its
# project word: "PAK Lithium Project", "Deloro Nickel-Cobalt Sulphide
# Project". The report hunter strips the same run from stored names
# (its _PROJECT_SUFFIX), so the list lives here and it imports it.
PROJECT_DESCRIPTOR = (
    r'(?:gold|silver|copper|zinc|lead|nickel|lithium|uranium|antimony|'
    r'cobalt|graphite|moly(?:bdenum)?|rare\s+earths?|polymetallic|'
    r'precious\s+metals?|base\s+metals?|tungsten|tin|tantalum|niobium|'
    r'manganese|vanadium|platinum|palladium|pg[em]s?|iron|'
    r'sulphide|sulfide|oxide|porphyry|tailings)'
)
# The words that make the mention before them a project, whatever precedes
# it ("in the Reefton Project", "in Reefton Tantalum Project"). 'district'
# is not one: "Drills Mactung in Macmillan Pass District" names the pass.
PROJECT_WORDS = ('project', 'property', 'mine', 'deposit', 'claims?', 'zone', 'goldfields?')


@functools.lru_cache(maxsize=16)
def project_word_ahead(words: tuple = PROJECT_WORDS) -> re.Pattern:
    """A descriptor run and one of `words`, read forward from a mention."""
    return re.compile(
        r'[\s-]+(?:' + PROJECT_DESCRIPTOR + r'[\s-]*)*?(?:' + '|'.join(words) + r')s?(?![a-z0-9])',
        re.IGNORECASE,
    )


def is_place_mention(text: str, span: tuple, words: tuple = PROJECT_WORDS) -> bool:
    """Whether the mention at text[span] reads as a place: "in X", or ", X"
    followed by a comma or the end, with no project word after it.

    The one place rule (review 3, S7): the report hunter applies it to
    stored names and this module to aliases, so one headline cannot read as
    a place for the one and a project for the other. Project rows are often
    named after the town or camp they sit in ('reefton' was picked for "...
    the Auld Creek Project in Reefton, New Zealand"), and a name followed by
    a project word is a project whatever precedes it.
    """
    start, end = span
    if project_word_ahead(words).match(text, end):
        return False
    before = text[:start]
    if re.search(r'(?<![a-z0-9])in\s+$', before):
        return True
    return bool(re.search(r',\s*$', before) and re.match(r'\s*(?:,|$)', text[end:]))


def _variant_spans(variant: str, text: str, company: str, is_alias: bool) -> list:
    """Spans of one variant in `text` (folded, company blanked): whole words
    (rule 1), the explicit form when the variant is in the company's name
    (rule 3), and for an alias no place mentions (rule 6)."""
    explicit = bool(company) and _pattern(variant, False).search(company) is not None
    spans = [m.span() for m in _pattern(variant, explicit).finditer(text)]
    if is_alias and not explicit:
        # An explicit match ends in its project word, so it is never a place.
        spans = [s for s in spans if not is_place_mention(text, s)]
    return spans


def _hits(candidates, text: str, raw: str, company: str) -> dict:
    """{project_id: (spans, matched_via_stem, stem_found_with_accents)}.

    `text` is folded with the company blanked out; `raw` is only lower-cased,
    for the accent-exact tiebreak.
    """
    hits = {}
    for pid, name, variants in candidates:
        spans, via_stem = set(), False
        for variant, is_stem, is_alias in variants:
            found = _variant_spans(variant, text, company, is_alias)
            if found:
                spans.update(found)
                via_stem = via_stem or is_stem
        if spans:
            stem = project_stem(name)
            hits[pid] = (frozenset(spans), via_stem, bool(stem) and _find(stem, raw))
    return hits


def alias_spans(alias: str, text: str, company_name: str = '') -> list[tuple[int, int]]:
    """Where `alias` is mentioned in `text` under rule 6, as sorted (start,
    end) offsets into the accent-folded text; [] when it is not.

    The one alias rule (review finding 9): match_project applies exactly this
    to a project's aliases, and the report hunter calls it for the aliases in
    a flag's headline, so the two cannot disagree on whether a headline names
    an alias. Rule 3 needs `company_name`, as in match_project.
    """
    if not isinstance(alias, str):   # Project.aliases is free JSON
        return []
    company = _fold(company_name)
    folded = _blank_company(_fold(text), _company_phrase(company_name))
    spans = set()
    for variant, _ in _alias_variants(alias):
        spans.update(_variant_spans(variant, folded, company, True))
    return sorted(spans)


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
    projects: iterable of (project_id, project_name) or (project_id,
    project_name, aliases) for ONE company; a 2-tuple's aliases come from
    aliased_projects() (rule 6).
    company_name: that company's name (rule 3). release_type: the release's
    type; the summary is consulted only for TECHNICAL_RELEASE_TYPES (rule 4).
    Returns the id of the project the release is about, or None.
    """
    candidates = []
    stored = None
    for row in projects:
        pid, name = row[0], row[1]
        if len(row) > 2:
            aliases = tuple(a for a in (row[2] or ()) if isinstance(a, str))
        else:
            if stored is None:
                stored = aliased_projects()
            aliases = stored[pid][2] if pid in stored else ()
        # (text, is_stem, is_alias): an alias text the name already yields
        # stays a name variant, so rule 6's place check never narrows a name.
        variants = tuple((text, is_stem, False) for text, is_stem in _variants(name or ''))
        for alias in aliases:
            for text, is_stem in _alias_variants(alias):
                if all(text != v[0] for v in variants):
                    variants += ((text, is_stem, True),)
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
