"""
Is a project's stored province or state its own? (SEO plan of 2026-12-09:
the project location audit before any location goes into a page title.)

`Project.province_state` was filled by onboarding's verifier and by
`backfill_project_locations`, whose gazetteer reads the company's releases
as a whole: "the province is the one the company mentions most". With
projects in two places the second one inherits the first one's province.
Honey Badger's Nanisivik Mine Area (Baffin Island, Nunavut) was stored under
Yukon, the company's Plata project's territory.

The test here is narrower: a province counts for a project only when a
sentence that names the project names the province. The sentences are the
project's own description, the first pages of the documents filed under the
project, and every sentence of the company's releases (headline and text)
that names the project or one of its aliases. The project's name and the
company's name are blanked out first ("Labrador Trough", "Yukon Metals"
are names, not places).

Verdicts (`audit_project`):
- `confirmed`: the stored province is named and no other place is named
  more often. The only verdict `Project.location_verified` is set from.
- `contradicted`: the stored province is never named, another is named at
  least twice (or once in the project's own description or report). The
  stored value is probably wrong: read the evidence and correct it.
- `disputed`: the stored province is named, another more often.
- `no_evidence`: no place is named near the project.
- `no_province`: nothing stored to check.

Provinces and states outside Canada and the US (Durango, Antofagasta) are
checked by their own stored name; only Canadian provinces and territories
and US states are known as rivals.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from core.project_linking import project_stem

# Canonical name -> the forms a release writes. Case-sensitive forms are
# the abbreviations ("BC", "NWT"), matched as written; full names are
# matched in any case.
CANADA = {
    'British Columbia': ['British Columbia', 'B.C.', 'BC'],
    'Alberta': ['Alberta'],
    'Saskatchewan': ['Saskatchewan'],
    'Manitoba': ['Manitoba'],
    'Ontario': ['Ontario'],
    'Quebec': ['Quebec', 'Québec'],
    'New Brunswick': ['New Brunswick'],
    'Nova Scotia': ['Nova Scotia'],
    'Prince Edward Island': ['Prince Edward Island'],
    'Newfoundland and Labrador': ['Newfoundland and Labrador', 'Newfoundland', 'Labrador'],
    'Yukon': ['Yukon'],
    'Northwest Territories': ['Northwest Territories', 'NWT', 'N.W.T.'],
    'Nunavut': ['Nunavut'],
}
# No 'Georgia' (a country, and a project name) and no bare 'Washington'
# (the city, and a common surname), as backfill_project_locations.
US = {s: [s] for s in [
    'Alaska', 'Arizona', 'Nevada', 'Idaho', 'Montana', 'Utah', 'Colorado', 'Wyoming',
    'New Mexico', 'California', 'Oregon', 'Minnesota', 'Michigan', 'Wisconsin',
    'South Dakota', 'North Dakota', 'Texas', 'Tennessee', 'North Carolina', 'South Carolina',
    'Virginia', 'Alabama', 'Maine', 'Vermont', 'New Hampshire', 'Pennsylvania', 'Kentucky',
    'Arkansas', 'Missouri', 'Oklahoma',
]}
US['Washington'] = ['Washington State']
KNOWN = {**CANADA, **US}

# Stored spellings that mean a known province.
STORED_ALIASES = {
    'bc': 'British Columbia', 'b.c.': 'British Columbia',
    'québec': 'Quebec', 'qc': 'Quebec',
    'nwt': 'Northwest Territories', 'n.w.t.': 'Northwest Territories',
    'nl': 'Newfoundland and Labrador', 'newfoundland': 'Newfoundland and Labrador',
    'labrador': 'Newfoundland and Labrador', 'newfoundland & labrador': 'Newfoundland and Labrador',
    'yukon territory': 'Yukon', 'washington state': 'Washington',
    'on': 'Ontario', 'sk': 'Saskatchewan', 'mb': 'Manitoba', 'ab': 'Alberta', 'nu': 'Nunavut',
    'yt': 'Yukon', 'nb': 'New Brunswick', 'ns': 'Nova Scotia',
}

SENTENCE = re.compile(r'(?<=[.!?])\s+(?=[A-Z0-9"“(])|\n+')
MIN_RIVAL = 2


def _fold(s: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))


def canonical(stored: str) -> str:
    """The stored province as a KNOWN key, or the stored text itself."""
    s = (stored or '').strip()
    if not s:
        return ''
    low = _fold(s).lower()
    if low in STORED_ALIASES:
        return STORED_ALIASES[low]
    for name in KNOWN:
        if _fold(name).lower() == low:
            return name
    return s


def _pattern(form: str) -> re.Pattern:
    flags = 0 if (form.isupper() or '.' in form) and len(form) <= 6 else re.IGNORECASE
    return re.compile(r'(?<![A-Za-z])' + re.escape(_fold(form)) + r'(?![A-Za-z])', flags)


def _compile(forms: list[str]) -> list[re.Pattern]:
    """Each folded form once, longest first: a mention is counted by the
    longest form it matches and then blanked ("Newfoundland and Labrador"
    is one mention, not three; "Québec" and "Quebec" fold to one form)."""
    seen, out = set(), []
    for f in sorted(forms, key=len, reverse=True):
        key = _fold(f)
        if key not in seen:
            seen.add(key)
            out.append(_pattern(f))
    return out


_KNOWN_PATTERNS = {name: _compile(forms) for name, forms in KNOWN.items()}


def _forms(name: str) -> list[re.Pattern]:
    return _KNOWN_PATTERNS.get(name) or _compile([name])


def _count(patterns: list[re.Pattern], text: str) -> int:
    n = 0
    for p in patterns:
        text, k = p.subn(' ', text)
        n += k
    return n


def _blank(text: str, names: list[str]) -> str:
    for n in names:
        if n and len(n) >= 4:
            text = re.sub(re.escape(_fold(n)), ' ', text, flags=re.IGNORECASE)
    return text


def project_terms(project) -> list[str]:
    """The project's name, its stem and its aliases, longest first."""
    terms = {project.name.strip()}
    stem = project_stem(project.name)
    if stem:
        terms.add(stem)
    for a in project.aliases or []:
        if isinstance(a, str) and len(a.strip()) >= 4:
            terms.add(a.strip())
    return sorted((t for t in terms if len(t) >= 4), key=len, reverse=True)


def _names_project(sentence: str, terms: list[str]) -> bool:
    low = sentence.lower()
    return any(re.search(r'(?<![a-z0-9])' + re.escape(_fold(t).lower()) + r'(?![a-z0-9])', low)
               for t in terms)


@dataclass
class Verdict:
    verdict: str
    stored: str = ''
    counts: dict = field(default_factory=dict)
    evidence: list = field(default_factory=list)  # (where, sentence) naming a place


def audit_project(project, release_texts, company_name: str = '', doc_texts=(),
                  sibling_names=()) -> Verdict:
    """`release_texts`: (label, text) of the company's releases (headline and
    body); `doc_texts`: (label, text) of documents filed under the project;
    `sibling_names`: the company's other projects' names and aliases, blanked
    like the project's own ("La Virginia" is not Virginia, "Texas Canyon" not
    Texas)."""
    stored = canonical(project.province_state)
    if not stored:
        return Verdict('no_province')
    terms = project_terms(project)
    blank_names = sorted(set(terms + [company_name, project.name] + list(sibling_names)),
                         key=len, reverse=True)
    rivals = dict(_KNOWN_PATTERNS)
    rivals.setdefault(stored, _forms(stored))

    counts: Counter = Counter()
    own: Counter = Counter()
    evidence = []

    def read(where: str, text: str, whole: bool):
        if not text:
            return
        for sentence in SENTENCE.split(_fold(text)):
            if not whole and not _names_project(sentence, terms):
                continue
            clean = _blank(sentence, blank_names)
            found = {}
            for name, patterns in rivals.items():
                n = _count(patterns, clean)
                if n:
                    found[name] = n
            # A release sentence naming two places is a portfolio list
            # ("projects across the Northwest Territories, Yukon and
            # Nunavut, including Sunrise Lake, Plata ... and Nanisivik"):
            # it places no one project. The project's own text still counts.
            if not whole and len(found) > 1:
                continue
            for name, n in found.items():
                counts[name] += n
                if whole:
                    own[name] += n
            if found and len(evidence) < 12:
                evidence.append((where, sentence.strip()[:300]))

    read('description', project.description or '', True)
    for label, text in doc_texts:
        read(label, text, True)
    for label, text in release_texts:
        read(label, text, False)

    n_stored = counts.get(stored, 0)
    others = {k: v for k, v in counts.items() if k != stored}
    top_other = max(others.values(), default=0)
    if n_stored and n_stored >= top_other:
        verdict = 'confirmed'
    elif n_stored:
        verdict = 'disputed'
    elif top_other >= MIN_RIVAL or any(v for k, v in own.items() if k != stored):
        verdict = 'contradicted'
    else:
        verdict = 'no_evidence'
    return Verdict(verdict, stored, dict(counts), evidence)


def sibling_names(project, siblings) -> list[str]:
    """The names and aliases of the company's other projects."""
    out = []
    for p in siblings:
        if p.id == project.id:
            continue
        out.append(p.name)
        out.extend(a for a in (p.aliases or []) if isinstance(a, str))
    return [n for n in out if n and len(n.strip()) >= 4]


def evidence_for(project, release_rows):
    """(release_texts, doc_texts) for audit_project from the database:
    `release_rows` are the company's (id, title, full_text) rows."""
    from core.models import DocumentChunk

    docs = []
    for doc_id, text in (DocumentChunk.objects.filter(document__project=project)
                         .order_by('document_id', 'chunk_index')
                         .values_list('document_id', 'text')[:6]):
        docs.append((f'document {doc_id}', text))
    releases = [(f'release {rid}', f'{title}.\n{body or ""}') for rid, title, body in release_rows]
    return releases, docs


def verify(company_ids=None, apply: bool = False, now=None) -> list[dict]:
    """Judge every active project of active companies (or of `company_ids`)
    and, with `apply`, write `location_verified` (True for `confirmed` only),
    `location_checked_at` and `location_note`. Returns one row a project."""
    from collections import defaultdict

    from django.utils import timezone

    from core.models import NewsRelease, Project

    now = now or timezone.now()
    projects = (Project.objects.filter(is_active=True, company__is_active=True)
                .select_related('company').order_by('company_id', 'id'))
    if company_ids:
        projects = projects.filter(company_id__in=company_ids)
    by_company = defaultdict(list)
    for p in projects:
        by_company[p.company_id].append(p)
    rows = []
    for cid, plist in by_company.items():
        release_rows = list(NewsRelease.objects.filter(company_id=cid)
                            .exclude(body_status='rejected')
                            .values_list('id', 'title', 'full_text'))
        for p in plist:
            releases, docs = evidence_for(p, release_rows)
            v = audit_project(p, releases, p.company.name, docs, sibling_names(p, plist))
            n = v.counts.get(v.stored, 0)
            if v.verdict == 'confirmed':
                where = v.evidence[0][0] if v.evidence else ''
                note = f'{v.stored} named in {n} sentence{"s" if n != 1 else ""} naming the project ({where})'
            else:
                rivals = ', '.join(f'{k} {c}' for k, c in sorted(v.counts.items(), key=lambda kv: -kv[1])
                                   if k != v.stored)
                note = v.verdict.replace('_', ' ') + (f': {rivals}' if rivals else '')
            rows.append({'project': p.id, 'name': p.name, 'company': p.company.name,
                         'stored': p.province_state, 'verdict': v.verdict,
                         'verified': v.verdict == 'confirmed', 'note': note[:300],
                         'counts': v.counts, 'evidence': v.evidence[:3]})
            if apply:
                Project.objects.filter(pk=p.pk).update(
                    location_verified=v.verdict == 'confirmed',
                    location_checked_at=now, location_note=note[:300])
    return rows
