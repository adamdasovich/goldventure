"""
Find service companies and dealers named in the issuer data.

A firm counts as mentioned only when a sentence names it AND says what it
did: samples shipped to a lab, a survey flown by a contractor, a report
prepared by a consultant, a placement led by a dealer. A bare name (a dealer
in an analyst-coverage line, a lab in a list of peers) is not a mention.
The role a firm can hold comes from its categories
(service_catalog.ROLES_BY_TOP_CATEGORY): a lab is never a lead agent.

Two confidences:
  0.8  the role cue sits in the same sentence as the name;
  0.6  only in the sentence before or after (the admin's review queue,
       ServiceMention.CONFIRM_THRESHOLD).
A financing record's lead_agent field gives 0.9: it is a structured field
that already says "agent".

Regex finds the mentions (6,842 releases a year run in well under a
minute); since 2026-12-08 a new mention is also put to Jev once
(jev_role_probability), which settles the review queue's surest cases. The pure part (split_sentences,
find_mentions, roles) takes plain arguments so core/tests_service_mentions
needs no database.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

MAX_EVIDENCE = 500
RELEASE_CONFIDENCE = 0.8
NEIGHBOUR_CONFIDENCE = 0.6
FINANCING_CONFIDENCE = 0.9

# (role, cue). Tried in order; a role may appear twice (a strong cue first,
# a weak one later). Cues are searched with the matched name blanked out,
# so "Major Drilling" or "SLR Consulting" never supplies its own cue.
_I = re.IGNORECASE
ROLE_CUES: List[Tuple[str, re.Pattern]] = [
    # A lab can hold no other role, so any sampling or analytical wording
    # beside its name is the lab at work ("Analytical work was completed by
    # ALS Canada Ltd.", "transportation to the Elko MSALABS facility").
    ('assay_lab', re.compile(
        r'\b(samples?|sampling|assay\w*|analy\w*|laborator\w*|QA\s*/\s*QC|pulps?|preparation|'
        r'geochemi\w*|metallurg\w*|ISO\s*/?\s*IEC\s*17025)\b|\bfire[- ]assay', _I)),
    ('driller', re.compile(r'\b(drill(ing|ed|s)?|rigs?|drillholes?|boreholes?)\b', _I)),
    ('geophysics', re.compile(
        r'\b(survey(s|ed)?|geophysic\w*|magnetics?|electromagnetic|induced polari[sz]ation|gravity|'
        r'radiometric|VTEM|ZTEM|MAG|EM|IP)\b', _I)),
    ('report_author', re.compile(
        r'\b(technical report|NI\s*43-101|mineral resource estimate|resource estimate|MRE|'
        r'preliminary economic assessment|PEA|pre-?feasibility|feasibility study|qualified persons?|QPs?)\b', _I)),
    ('lead_agent', re.compile(
        r'\b(lead agent|co-lead\w*|lead underwriter|underwrit\w*|bookrunners?|agency agreement|'
        r'bought deal|syndicate)\b', _I)),
    ('finder', re.compile(r"\bfinders?\b|\bfinder'?s'? fees?\b", _I)),
    ('lead_agent', re.compile(r'\bagents?\b|\bbrokered\b', _I)),
    ('consultant', re.compile(
        r'\b(engaged|retained|appointed|commissioned|contracted|hired|consultants?|consulting|'
        r'independent)\b', _I)),
]
# A neighbouring sentence may supply any cue but the generic consultant one,
# which matches too much prose to be trusted at a distance.
NEIGHBOUR_ROLES = {'assay_lab', 'driller', 'geophysics', 'report_author', 'lead_agent', 'finder'}

# Tokens after which a period does not end a sentence. Lower case, without
# the period; single capitals (initials) are handled separately.
ABBREVIATIONS = frozenset((
    'inc', 'ltd', 'corp', 'co', 'cos', 'no', 'nos', 'mr', 'mrs', 'ms', 'dr', 'st', 'mt', 'ft', 'jr', 'sr',
    'p', 'geo', 'eng', 'ing', 'approx', 'e.g', 'i.e', 'u.s', 'vs', 'fig', 'figs', 'ph', 'msc', 'bsc',
    'sa', 's.a', 's.a.c', 'plc', 'llc', 'lp', 'ulc', 'ltda', 'gmbh', 'pty', 'cia', 'av', 'approx',
    'a.g.p', 'est', 'dept', 'univ', 'assoc', 'bros', 'int', 'intl',
))
_SENTENCE_END = re.compile(r'(?<=[.!?])["\')\]]?\s+(?=["\'(\[]?[A-Z0-9])')
_LAST_TOKEN = re.compile(r'(?<![A-Za-z.])([A-Za-z][A-Za-z.]{0,15})\.["\')\]]?$')


def split_sentences(text: str) -> List[str]:
    """Sentences of `text`, not split after "Inc.", "Ltd.", "No." or an
    initial: "Red Cloud Securities Inc. (the "Agent")" stays one sentence.
    Newlines end a sentence too (release text keeps its paragraphs)."""
    out: List[str] = []
    for para in re.split(r'\n\s*\n|\r\n\s*\r\n', text or ''):
        para = re.sub(r'\s+', ' ', para).strip()
        if not para:
            continue
        pieces = _SENTENCE_END.split(para)
        buf = ''
        for piece in pieces:
            buf = f'{buf} {piece}'.strip() if buf else piece
            # Only the piece's own tail: searching the whole growing buffer
            # after every "Inc." is quadratic on a one-paragraph release.
            last = _LAST_TOKEN.search(piece[-24:])
            if last:
                token = last.group(1).lower()
                if token in ABBREVIATIONS or len(token) == 1:
                    continue  # the period belongs to an abbreviation or an initial
            out.append(buf)
            buf = ''
        if buf:
            out.append(buf)
    return out


@dataclass(frozen=True)
class AliasPattern:
    provider_id: int
    alias: str
    roles: Tuple[str, ...]
    regex: re.Pattern
    # The alias's first word, lower case unless case_sensitive: a plain
    # substring test (C speed) that rules most texts out before any regex.
    needle: str = ''
    case_sensitive: bool = False


@dataclass
class Found:
    provider_id: int
    alias: str
    role: str
    evidence: str
    confidence: float


def alias_regex(alias: str, case_sensitive: bool) -> re.Pattern:
    """The alias as a whole word. Lookarounds rather than \\b, so aliases
    that start or end with '&' or '.' ("P&E", "A.G.P.") still anchor."""
    flags = 0 if case_sensitive else re.IGNORECASE
    body = re.escape(alias.strip()).replace(r'\ ', r'\s+')
    return re.compile(rf'(?<![\w&]){body}(?![\w&])', flags)


def compile_patterns(rows: Iterable[Tuple[int, str, bool, Sequence[str]]]) -> List[AliasPattern]:
    """rows: (provider_id, alias, case_sensitive, roles). Longest alias
    first, so "ALS Global" is tried before "ALS"."""
    pats = []
    for pid, alias, cs, roles in rows:
        alias = (alias or '').strip()
        if not alias or not roles:
            continue
        first = alias.split()[0]
        pats.append(AliasPattern(pid, alias, tuple(roles), alias_regex(alias, cs),
                                 needle=first if cs else first.lower(), case_sensitive=bool(cs)))
    return sorted(pats, key=lambda p: -len(p.alias))


def _evidence(sentence: str, start: int, end: int) -> str:
    if len(sentence) <= MAX_EVIDENCE:
        return sentence
    half = (MAX_EVIDENCE - (end - start)) // 2
    lo = max(0, start - half)
    hi = min(len(sentence), lo + MAX_EVIDENCE)
    return sentence[lo:hi]


# Roles in report and author-list sentences (2026-11-10). The lab cue is
# tried first and such sentences are full of lab-ish words, so G Mining
# Services, AGP and Moose Mountain (which onboarding also gave lab
# categories) and SGS (a lab here, an MRE author in its QP lines) all came
# out as labs:
#   "Louis-Pierre Gignac, P.Eng., G Mining Services Inc., for mining and
#    metallurgical recovery"            -> report author
#   "... cost estimation, financial analysis, AGP Mining Consultants Inc
#    covering mine engineering"         -> report author
#   "Moose Mountain ... will manage preparation of the PEA" -> report author
#   "Allan Armitage, Ph.D., P.Geo., SGS Canada Inc. - 2025 Mineral Resource
#    Estimate"                          -> no role (SGS is only a lab here)
# while these stay lab work:
#   "samples supporting the Mineral Resource Estimate were prepared and
#    analyzed by ... MSALABS"
#   "delivered to AGAT Laboratories ... processed for Sodium Peroxide
#    Fusion", in a sentence that ends with the QP's sign-off.
_REPORT_CUE = next(cue for role, cue in ROLE_CUES if role == 'report_author')
# A person's designation or the report itself, read beside the firm's name.
_AUTHORSHIP = re.compile(
    r'\b(qualified persons?|QPs?|technical report|authors?|authored)\b|\bP\.\s?(Geo|Eng)\b', _I)
# Words that prove lab work when they sit beside the name. Narrower than the
# lab cue: "metallurgical", "preparation" and "financial analysis" are also
# what engineers write.
_LAB_NEAR = re.compile(
    r'\b(samples?|assay\w*|analy[sz]ed|analytical|laborator\w*|pulps?|geochemi\w*|ISO\s*/?\s*IEC\s*17025)\b'
    r'|\bfire[- ]assay', _I)
# How far either side of the firm's name "beside" reaches.
LAB_NEAR_CHARS = 40


def _role_in(text: str, roles: Sequence[str], allowed: Optional[set] = None,
             near: Optional[str] = None) -> Optional[str]:
    """The firm's role in `text`; `near` is the text either side of its name.

    A firm that can be a report author is one in a sentence about a report
    or study, unless lab words sit beside its name. A lab whose name sits
    beside a person's designation (an author line) needs lab words there
    too, or it has no role in that sentence."""
    candidates = [r for r in roles if allowed is None or r in allowed]
    lab_near = bool(near and _LAB_NEAR.search(near))
    if 'report_author' in candidates and _REPORT_CUE.search(text) and not lab_near:
        return 'report_author'
    author_near = bool(near and _AUTHORSHIP.search(near))
    for role, cue in ROLE_CUES:
        if role in candidates and cue.search(text):
            if role == 'assay_lab' and author_near and not lab_near:
                continue
            return role
    return None


MAX_TEXT_CHARS = 300_000
_BINARY_SAMPLE = 20_000
_BINARY_LIMIT = 200


def looks_binary(text: str) -> bool:
    """A body stored as raw PDF bytes (~2.5 MB of them on some releases,
    2026-11-09): replacement characters and control codes, not prose."""
    sample = text[:_BINARY_SAMPLE]
    bad = sample.count('�') + sum(1 for ch in sample if ord(ch) < 32 and ch not in '\n\r\t')
    return bad > _BINARY_LIMIT


def find_mentions(text: str, patterns: Sequence[AliasPattern]) -> List[Found]:
    """One Found per (provider, role) in `text`, the most confident kept.
    A binary body is skipped and a very long one read to MAX_TEXT_CHARS."""
    if not text or not patterns or looks_binary(text):
        return []
    text = text[:MAX_TEXT_CHARS]
    lower = text.lower()
    present = [p for p in patterns
               if (p.needle in text if p.case_sensitive else p.needle in lower) and p.regex.search(text)]
    if not present:
        return []
    sentences = split_sentences(text)
    found: Dict[Tuple[int, str], Found] = {}
    for i, sentence in enumerate(sentences):
        claimed: List[Tuple[int, int]] = []
        for p in present:
            m = next((m for m in p.regex.finditer(sentence)
                      if not any(a <= m.start() < b or a < m.end() <= b for a, b in claimed)), None)
            if m is None:
                continue
            claimed.append((m.start(), m.end()))
            blanked = sentence[:m.start()] + ' FIRM ' + sentence[m.end():]
            beside = sentence[max(0, m.start() - LAB_NEAR_CHARS):m.start()] + ' ' +                 sentence[m.end():m.end() + LAB_NEAR_CHARS]
            role = _role_in(blanked, p.roles, near=beside)
            confidence = RELEASE_CONFIDENCE
            if role is None:
                near = ' '.join(sentences[max(0, i - 1):i] + sentences[i + 1:i + 2])
                role = _role_in(near, p.roles, NEIGHBOUR_ROLES)
                confidence = NEIGHBOUR_CONFIDENCE
            if role is None:
                continue
            key = (p.provider_id, role)
            if key not in found or found[key].confidence < confidence:
                found[key] = Found(p.provider_id, p.alias, role, _evidence(sentence, m.start(), m.end()),
                                   confidence)
    return list(found.values())


def find_in_lead_agent(text: str, patterns: Sequence[AliasPattern]) -> List[Found]:
    """Dealers in a Financing.lead_agent string ("Cormark Securities Inc.
    (with Canaccord Genuity Corp. and Haywood Securities Inc.)")."""
    if not text:
        return []
    role = 'finder' if re.search(r'\bfinders?\b', text, re.IGNORECASE) else 'lead_agent'
    out: Dict[int, Found] = {}
    claimed: List[Tuple[int, int]] = []
    for p in patterns:
        if role not in p.roles:
            continue
        m = next((m for m in p.regex.finditer(text)
                  if not any(a <= m.start() < b for a, b in claimed)), None)
        if m is None or p.provider_id in out:
            continue
        claimed.append((m.start(), m.end()))
        out[p.provider_id] = Found(p.provider_id, p.alias, role, text[:MAX_EVIDENCE], FINANCING_CONFIDENCE)
    return list(out.values())


# ---------------------------------------------------------------------------
# database side
# ---------------------------------------------------------------------------

def load_patterns(provider_ids: Optional[Iterable[int]] = None) -> List[AliasPattern]:
    from .models.services import ServiceProvider, ServiceProviderAlias
    from .service_catalog import roles_for

    # An opted-out firm is still extracted: its profile is hidden, but the
    # mentions are facts about the issuers' work and stay on their pages.
    providers = ServiceProvider.objects.filter(is_active=True, is_deleted=False)
    if provider_ids is not None:
        providers = providers.filter(id__in=list(provider_ids))
    roles = {p.id: roles_for(p.kind, [c.slug for c in p.categories.all()])
             for p in providers.prefetch_related('categories')}
    rows = ServiceProviderAlias.objects.filter(provider_id__in=list(roles)).values_list(
        'provider_id', 'alias', 'case_sensitive')
    return compile_patterns((pid, alias, cs, roles[pid]) for pid, alias, cs in rows)


def trusted_provider_ids() -> set:
    """Firms an admin has trusted (ServiceProvider.mentions_trusted_at)."""
    from .models.services import ServiceProvider
    return set(ServiceProvider.objects.filter(mentions_trusted_at__isnull=False).values_list('id', flat=True))


# ---------------------------------------------------------------------------
# Jev's reading of a mention (2026-12-08)
# ---------------------------------------------------------------------------
#
# The extractor finds a firm and a role word; whether the sentence says the
# firm did that work for the company is a reader's call. Replayed 2026-12-08
# over the 262 mentions at 0.6 and 200 confirmed at 0.8, the question below:
# of the 173 pending at 0.6, 59 scored >= 0.9 (labs named for the core they
# assayed, an agent named in the agency agreement) and 31 under 0.1 (a QA/QC
# paragraph naming no survey, co-founders' and executives' biographies);
# the reviewed rows' labels are noisy (bulk confirmations include such
# biographies), and the two rejected rows Jev scored >= 0.9 were a bare
# firm-name line and "Labwork will be performed by SGS". Of the 200
# confirmed at 0.8, ten scored under 0.3, nearly all biographies. The queue
# was settled that evening at 0.90 and read in full: the confirmations at
# 0.90-0.91 included SGS named for a QA/QC recommendation (an author, not
# the lab), so confirming starts at 0.92 and those six went back.

ROLE_TEXT = {
    'assay_lab': 'prepared or analysed samples, as the assay or analytical laboratory,',
    'driller': 'did the drilling, as the drilling contractor,',
    'geophysics': 'flew or ran a geophysical survey, as the survey contractor,',
    'report_author': 'prepared or authored a technical report, mineral resource estimate or economic study, '
                     'or supplied a qualified person for one,',
    'lead_agent': 'acted as agent, underwriter or bookrunner of a financing',
    'finder': "acted as a finder of a financing (received a finder's fee)",
    'consultant': 'was engaged or retained to do work as a consultant or contractor',
}
WINDOW_CHARS = 600


def mention_window(text: str, evidence: str) -> str:
    """The evidence sentence with about WINDOW_CHARS either side, from the
    release text (the neighbouring sentence is where a 0.6 cue sits)."""
    text = text or ''
    ev = evidence or ''
    i = text.find(ev[:80]) if ev else -1
    if i < 0:
        return ev
    return text[max(0, i - WINDOW_CHARS): i + len(ev) + WINDOW_CHARS]


def jev_role_probability(company: str, firm: str, role: str, text: str) -> Optional[float]:
    """Jev's probability that `text` says `firm` did `role`'s work for
    `company`; None when Jev is off or gave no answer."""
    from . import jev
    if role not in ROLE_TEXT or not (text or '').strip() or not jev.is_enabled():
        return None
    try:
        from typesafe_sdk import Noul
    except ImportError:
        return None
    question = Noul(instructions=(
        f"Does `text` say that `firm` {ROLE_TEXT[role]} for `company`? Answer no when `firm` is only "
        "named (as a peer, a shareholder, an analyst, an award, a past employer of a person) or did work "
        "for another company or of another kind."))
    response = jev.ask({'company': company or 'the company', 'firm': firm, 'text': text[:2500]},
                       {'did_role': question}, purpose='service_role')
    try:
        return float(response.answers['did_role'].noul) if response is not None else None
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def jev_role_status(p: float, confidence: float, trusted: bool) -> str:
    """'confirmed', 'rejected' or '' (leave to the usual rule) for a new
    mention Jev scored `p`. JEV['SERVICE_ROLE_CONFIRM'] / ['SERVICE_ROLE_REJECT']."""
    from django.conf import settings
    from .models.services import ServiceMention
    conf = getattr(settings, 'JEV', {})
    yes, no = float(conf.get('SERVICE_ROLE_CONFIRM', 0.92)), float(conf.get('SERVICE_ROLE_REJECT', 0.1))
    if confidence < ServiceMention.CONFIRM_THRESHOLD:
        if p >= yes:
            return 'confirmed'
        if p < no:
            return 'rejected'
    elif trusted and p < no:
        return 'pending'        # a trusted firm's mention waits for a person
    return ''


def save_found(found: Sequence[Found], *, company_id: int, mentioned_on, project_id=None,
               news_release_id=None, financing_id=None, source: str = 'release',
               trusted_ids: Optional[set] = None, text: str = '') -> Tuple[int, int]:
    """(created, updated). A rejected mention is never revived; a pending one
    takes a more confident reading's evidence. A new mention of a trusted
    firm at or above CONFIRM_THRESHOLD is saved confirmed (reviewed_by empty:
    confirmed by the firm-level trust, not by a person).

    With the release's `text`, a new mention is also put to Jev once
    (jev_role_status, 2026-12-08): a neighbour-sentence mention (0.6) Jev is
    sure of (0.92) is saved confirmed, one it is sure is not that work rejected,
    and a trusted firm's mention Jev is sure is not that work (an
    executive's biography naming a past employer) waits for review instead
    of being confirmed. Jev's probability is kept on the row."""
    from django.utils import timezone
    from .models.services import ServiceMention

    trusted_ids = trusted_ids or set()
    created = updated = 0
    company_name = None
    for f in found:
        key = {'provider_id': f.provider_id, 'role': f.role}
        if news_release_id:
            key['news_release_id'] = news_release_id
        elif financing_id:
            key['financing_id'] = financing_id
        else:
            continue
        defaults = {'company_id': company_id, 'project_id': project_id, 'source': source,
                    'alias': f.alias[:200], 'evidence': f.evidence[:MAX_EVIDENCE],
                    'mentioned_on': mentioned_on, 'confidence': f.confidence}
        trusted = f.provider_id in trusted_ids and f.confidence >= ServiceMention.CONFIRM_THRESHOLD
        if trusted:
            defaults.update(status='confirmed', reviewed_at=timezone.now())
        if text and source == 'release' and (trusted or f.confidence < ServiceMention.CONFIRM_THRESHOLD) \
                and not ServiceMention.objects.filter(**key).exists():
            if company_name is None:
                from .models import Company
                from .jev import label_of
                name, former = Company.objects.filter(id=company_id).values_list(
                    'name', 'former_names').first() or ('', '')
                company_name = label_of(name or '', former or '')
            p = jev_role_probability(company_name, f.alias, f.role, mention_window(text, f.evidence))
            if p is not None:
                defaults['jev_role_p'] = round(p, 4)
                status = jev_role_status(p, f.confidence, trusted)
                if status:
                    defaults.update(status=status, reviewed_at=None if status == 'pending' else timezone.now())
        row, made = ServiceMention.objects.get_or_create(**key, defaults=defaults)
        if made:
            created += 1
        elif row.status == 'pending' and f.confidence > row.confidence:
            row.confidence, row.evidence, row.alias = f.confidence, f.evidence[:MAX_EVIDENCE], f.alias[:200]
            row.save(update_fields=['confidence', 'evidence', 'alias'])
            updated += 1
    return created, updated


def extract(days: int = 365, company_id: Optional[int] = None, provider_ids=None,
            release_ids: Optional[Iterable[int]] = None, apply: bool = False,
            include_financings: bool = True, recent_body_hours: Optional[int] = None) -> Dict:
    """Run the extractor over stored releases (and financing lead agents).
    Dry run unless apply: the summary counts what would be written, by
    provider. Returns {'releases', 'financings', 'found', 'created',
    'updated', 'by_provider': {provider_id: {role: n}}}.
    recent_body_hours: also take any release whose body was fetched in that
    window, however old the release (the nightly run: the 2:15 AM sweep
    fetches bodies across 30 days)."""
    from django.db.models import Q
    from django.utils import timezone
    from .models import Financing, NewsRelease
    from .trading_calendar import today_et

    patterns = load_patterns(provider_ids)
    trusted = trusted_provider_ids()
    summary = {'releases': 0, 'financings': 0, 'found': 0, 'created': 0, 'updated': 0,
               'by_provider': {}, 'patterns': len(patterns)}
    if not patterns:
        return summary

    def tally(found):
        for f in found:
            roles = summary['by_provider'].setdefault(f.provider_id, {})
            roles[f.role] = roles.get(f.role, 0) + 1
        summary['found'] += len(found)

    since = today_et() - timedelta(days=days)
    releases = NewsRelease.objects.exclude(full_text='')
    if release_ids is not None:
        releases = releases.filter(id__in=list(release_ids))
    elif recent_body_hours:
        checked = timezone.now() - timedelta(hours=recent_body_hours)
        releases = releases.filter(Q(release_date__gte=since) | Q(body_checked_at__gte=checked))
    else:
        releases = releases.filter(release_date__gte=since)
    if company_id:
        releases = releases.filter(company_id=company_id)
    for r in releases.only('id', 'company_id', 'project_id', 'release_date', 'full_text').iterator(chunk_size=200):
        summary['releases'] += 1
        found = find_mentions(r.full_text, patterns)
        if not found:
            continue
        tally(found)
        if apply:
            c, u = save_found(found, company_id=r.company_id, project_id=r.project_id,
                              mentioned_on=r.release_date, news_release_id=r.id, source='release',
                              trusted_ids=trusted, text=r.full_text)
            summary['created'] += c
            summary['updated'] += u

    if include_financings and release_ids is None:
        fins = Financing.objects.exclude(lead_agent='').filter(announced_date__gte=since)
        if company_id:
            fins = fins.filter(company_id=company_id)
        for fin in fins.only('id', 'company_id', 'announced_date', 'lead_agent').iterator(chunk_size=200):
            summary['financings'] += 1
            found = find_in_lead_agent(fin.lead_agent, patterns)
            if not found:
                continue
            tally(found)
            if apply:
                c, u = save_found(found, company_id=fin.company_id, mentioned_on=fin.announced_date,
                                  financing_id=fin.id, source='financing', trusted_ids=trusted)
                summary['created'] += c
                summary['updated'] += u
    return summary


def reclassify(provider_ids=None, apply: bool = False) -> Dict:
    """Re-read every stored release mention with the current rules and move
    any whose role changed: the firm is still named in the release, but in
    another role (the 2026-11-10 report-author fix). The wrong-role row is
    deleted and the right one saved through save_found, so a trusted firm's
    new row is confirmed as before. A firm still named in the release but in
    no role now (SGS in an author list) loses the row; a firm whose name is
    gone from the text is left alone (the body may have been re-fetched).
    Rejected rows are never touched. Returns {'releases', 'moved': {(provider_id, old, new): n},
    'deleted', 'created'}."""
    from collections import defaultdict
    from .models import NewsRelease
    from .models.services import ServiceMention

    patterns = load_patterns(provider_ids)
    trusted = trusted_provider_ids()
    out = {'releases': 0, 'moved': {}, 'deleted': 0, 'created': 0}
    if not patterns:
        return out
    by_id = {p.provider_id for p in patterns}
    rows = (ServiceMention.objects.filter(source='release', news_release__isnull=False, provider_id__in=by_id)
            .exclude(status='rejected').values('id', 'provider_id', 'role', 'news_release_id'))
    by_release = defaultdict(list)
    for r in rows:
        by_release[r['news_release_id']].append(r)
    for rel in NewsRelease.objects.filter(id__in=list(by_release)).only(
            'id', 'company_id', 'project_id', 'release_date', 'full_text').iterator(chunk_size=200):
        out['releases'] += 1
        stored = by_release[rel.id]
        wanted = {p for p in {r['provider_id'] for r in stored}}
        found = [f for f in find_mentions(rel.full_text, [p for p in patterns if p.provider_id in wanted])]
        roles_now = defaultdict(set)
        for f in found:
            roles_now[f.provider_id].add(f.role)
        text = (rel.full_text or '')[:MAX_TEXT_CHARS]
        named = {p.provider_id for p in patterns if p.provider_id in wanted and p.regex.search(text)}
        stale = [r for r in stored if r['provider_id'] in named and r['role'] not in roles_now.get(r['provider_id'], set())]
        if not stale:
            continue
        have = {(r['provider_id'], r['role']) for r in stored}
        fresh = [f for f in found if f.provider_id in {r['provider_id'] for r in stale}
                 and (f.provider_id, f.role) not in have]
        for r in stale:
            new = ','.join(sorted(roles_now[r['provider_id']])) or '(no role)'
            key = (r['provider_id'], r['role'], new)
            out['moved'][key] = out['moved'].get(key, 0) + 1
        if apply:
            ServiceMention.objects.filter(id__in=[r['id'] for r in stale]).delete()
            out['deleted'] += len(stale)
            c, _u = save_found(fresh, company_id=rel.company_id, project_id=rel.project_id,
                               mentioned_on=rel.release_date, news_release_id=rel.id, source='release',
                               trusted_ids=trusted)
            out['created'] += c
    return out
