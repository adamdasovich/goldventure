"""
Which equity rounds may be missing the LIFE mark (`Financing.is_life`), read
from the releases tied to them.

The LIFE guide, the monthly financing report and the weekly roundups count
`is_life`. On 2026-12-09 the old `backfill_life_flag` listed 82 unmarked
rounds, 81 of them because their NOTES held the word ("LIFE is not
mentioned", "separate from the LIFE offering"): its --apply would have
marked about 80 rounds that are not LIFE rounds. The release is the test.
Of the 51 unmarked rounds with a tied release whose text names the Listed
Issuer Financing Exemption, 32 were LIFE rounds (the guide's 12 months went
from 50 rounds and C$902M to 78 and C$1.40B) and 19 were not: the exemption
named was another round's (a LIFE offering beside a concurrent placement
recorded as its own round), a footer's or a forward-looking paragraph's, a
plan the company dropped before closing, or a slip in a prospectus
offering's release. So a hit here is a round to READ, never one to mark by
rule.

Why rounds went unmarked (the 32): 20 were made before the extraction
existed and its later reading never reached the round; 7 were read from a
headline with no body on file; 3 were batch rows nobody read; on 2 the
announcement's reading said LIFE and the closing's did not.

A candidate is an unmarked equity round that has not been read and settled,
with either a tied release whose text or title names the exemption, or a
tied flag whose extraction said `is_life`. Tied: the source flag's release,
every flag whose `created_financing` is the round, every amendment's flag,
and the release at `press_release_url`.

A person (or a session) reads each candidate and then either marks it
(`mark`) or settles it as not this round's exemption (`settle`), which
writes a `LIFE read <day>: ...` line into the round's notes so it is not
listed again. `manage.py backfill_life_flag` is the tool; the nightly
financing hygiene counts what is waiting and the Monday quality mail says so.
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

from django.db.models import Q

# The acronym in capitals ("LIFE Offering", "LIFE Units"), the title-case
# "Life Offering" of a headline, the exemption's name, its place in the
# instrument, its form and the blanket order that raised its limits.
# Not "LIFE OF MINE" in a headline set in capitals.
EXEMPTION = re.compile(
    r'\bLIFE\b(?!\s+OF\s+MINE)'
    r'|(?i:\blife\s+offering)'
    r'|(?i:listed\s+issuer\s+financing)'
    r'|\bPart\s+5A(?:\.\d+)?\b'
    r'|45-106F19|45-935'
)

# The same test as two cheap database filters, so the texts of every tied
# release are not pulled into memory (PostgreSQL: \y is a word boundary).
_SQL_CASED = r'\yLIFE\y|\yPart\s+5A|45-106F19|45-935'
_SQL_ANY_CASE = r'life\s+offering|listed\s+issuer\s+financing'

# Notes line that says a round was read and is not a LIFE round.
SETTLED_MARK = 'LIFE read '
MARKED_NOTE = 'is_life set {day}: its release ({release}) says securities were sold under the Listed Issuer Financing Exemption.'
SETTLED_NOTE = SETTLED_MARK + '{day}: not marked. {reason}'


def names_exemption(text: Optional[str]) -> bool:
    return bool(text) and bool(EXEMPTION.search(text))


def exemption_sentences(text: Optional[str], limit: int = 2, width: int = 360) -> List[str]:
    """The first sentences of a text that name the exemption, each cut to
    `width` characters around the name."""
    flat = re.sub(r'\s+', ' ', text or '')
    out: List[str] = []
    for sentence in re.split(r'(?<=[.!?])\s+(?=[A-Z"“(])', flat):
        m = EXEMPTION.search(sentence)
        if not m:
            continue
        if len(sentence) > width:
            start = max(0, m.start() - width // 2)
            sentence = sentence[start:start + width]
        if sentence not in out:
            out.append(sentence)
        if len(out) >= limit:
            break
    return out


def is_settled(notes: Optional[str]) -> bool:
    return SETTLED_MARK in (notes or '')


def _unread_rounds():
    from core.models import Financing
    return (Financing.objects
            .filter(is_deleted=False, is_life=False, financing_type__in=Financing.EQUITY_TYPES)
            .exclude(notes__contains=SETTLED_MARK))


def candidates(ids: Optional[Iterable[int]] = None) -> List[Dict]:
    """Unmarked, unread equity rounds whose releases name the exemption or
    whose flags were read as LIFE. Oldest announcement first. Five queries
    whatever the number of rounds."""
    from core.models import FinancingAmendment, NewsRelease, NewsReleaseFlag

    qs = _unread_rounds().select_related('company')
    if ids is not None:
        qs = qs.filter(id__in=list(ids))
    rounds = {f.id: f for f in qs}
    if not rounds:
        return []

    # flag id -> the rounds it is tied to
    flag_rounds: Dict[int, set] = {}
    for f in rounds.values():
        if f.source_news_flag_id:
            flag_rounds.setdefault(f.source_news_flag_id, set()).add(f.id)
    for fid, flag_id in (FinancingAmendment.objects
                         .filter(financing_id__in=rounds, source_news_flag__isnull=False)
                         .values_list('financing_id', 'source_news_flag_id')):
        flag_rounds.setdefault(flag_id, set()).add(fid)
    flags = list(
        NewsReleaseFlag.objects
        .filter(Q(id__in=list(flag_rounds)) | Q(created_financing_id__in=list(rounds)))
        .values('id', 'news_release_id', 'created_financing_id', 'extracted_terms')
    )
    release_rounds: Dict[int, set] = {}
    said: Dict[int, List[int]] = {}
    for fl in flags:
        tied = set(flag_rounds.get(fl['id'], ()))
        if fl['created_financing_id'] in rounds:
            tied.add(fl['created_financing_id'])
        for fid in tied:
            release_rounds.setdefault(fl['news_release_id'], set()).add(fid)
            if (fl['extracted_terms'] or {}).get('is_life') is True:
                said.setdefault(fid, []).append(fl['id'])

    # the release at press_release_url, when it is the company's own row
    by_url: Dict[str, List] = {}
    for f in rounds.values():
        if f.press_release_url:
            by_url.setdefault(f.press_release_url, []).append(f)
    if by_url:
        for rid, url, company_id in (NewsRelease.objects.filter(url__in=list(by_url))
                                     .values_list('id', 'url', 'company_id')):
            for f in by_url.get(url, ()):
                if f.company_id == company_id:
                    release_rounds.setdefault(rid, set()).add(f.id)

    naming: Dict[int, List[Dict]] = {}
    if release_rounds:
        hits = (
            NewsRelease.objects.filter(id__in=list(release_rounds))
            .filter(Q(full_text__regex=_SQL_CASED) | Q(full_text__iregex=_SQL_ANY_CASE)
                    | Q(title__regex=_SQL_CASED) | Q(title__iregex=_SQL_ANY_CASE))
            .defer('search_vector').order_by('release_date', 'id')
        )
        for r in hits:
            # The database test is the wide one: "LIFE OF MINE" passes it.
            in_title, in_text = names_exemption(r.title), names_exemption(r.full_text)
            if not (in_title or in_text):
                continue
            row = {
                'release_id': r.id, 'date': r.release_date, 'title': r.title or '', 'url': r.url or '',
                'sentences': exemption_sentences(r.full_text) if in_text else [],
            }
            for fid in release_rounds[r.id]:
                naming.setdefault(fid, []).append(row)

    out = []
    for fid in sorted(set(naming) | set(said), key=lambda i: (rounds[i].announced_date, i)):
        f = rounds[fid]
        out.append({
            'financing': f,
            'releases': naming.get(fid, []),
            'flags_read_as_life': sorted(said.get(fid, [])),
        })
    return out


def waiting_count() -> int:
    return len(candidates())


def mark(financing, release_id: Optional[int], day) -> None:
    """Set the LIFE mark, with the release that says so in the notes."""
    release = f'R{release_id}' if release_id else 'read by the editor'
    line = MARKED_NOTE.format(day=day.isoformat(), release=release)
    financing.is_life = True
    financing.notes = f'{financing.notes or ""}\n{line}'.strip()
    financing.save(update_fields=['is_life', 'notes', 'updated_at'])


def settle(financing, reason: str, day) -> None:
    """Record that the round was read and is not a LIFE round."""
    reason = ' '.join((reason or '').split()) or "The exemption its release names is not this round's own."
    line = SETTLED_NOTE.format(day=day.isoformat(), reason=reason)
    financing.notes = f'{financing.notes or ""}\n{line}'.strip()
    financing.save(update_fields=['notes', 'updated_at'])


def mail_lines() -> List[str]:
    """One line for the Monday quality mail; nothing when no round waits."""
    n = waiting_count()
    if not n:
        return []
    return ['', f'Equity rounds whose release names the LIFE exemption, not marked and not read: {n} '
                f'(manage.py backfill_life_flag lists each with the sentence; read, then --ids or --not-life)']
