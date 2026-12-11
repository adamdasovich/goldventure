"""
Quirk detection for the financial-document pipeline.

Every investor-relations site labels its filings a little differently, and
the parser is only as good as the labels it has seen. On the very first dry
run a company whose filenames start with "1911-" (its name) was catalogued
as fiscal 1911. That was caught because someone read the log; this module
is the version that does not depend on that.

A quirk is a catalogue row, or a processed document, whose classification is
internally implausible. Each check yields a short machine-readable flag; the
row stores the flags (`review_flags`) and a `needs_review` bit for the hard
ones, and the hunt logs every flagged row together with the exact inputs
that produced it — link text, URL, row/heading context, year-end — so the
case can be reproduced in a unit test, the parser fixed, and the catalogue
re-classified without another crawl (`manage.py reclassify_financial_documents`).

Pure functions, no Django imports: the same code runs in the tasks, the
management commands and the tests.
"""

from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import unquote, urlparse

# Flag -> (hard?, what it means). Hard flags set needs_review; soft ones are
# recorded for the report but do not by themselves ask for a human.
FLAG_DESCRIPTIONS: Dict[str, Tuple[bool, str]] = {
    'period_unknown': (True, 'no fiscal year could be read from the link, filename or context'),
    'quarter_unknown': (True, 'an interim filing with neither a quarter nor a period end'),
    'quarter_unresolved': (False, 'period end known; the quarter number waits on the year-end'),
    'future_period': (True, 'the period lies in the future'),
    'duplicate_period': (True, 'another row of this company has the same kind, year and quarter'),
    'year_end_conflict': (True, "this annual filing's period end disagrees with the learned year-end"),
    'sections_incomplete': (True, 'the expected statement or MD&A sections were not found in the text'),
    'mostly_unclassified': (True, 'most chunks could not be assigned to any section'),
    'kind_from_context': (False, 'the kind was read from the row/heading, not the link itself'),
    'low_score': (False, 'classification score between the catalogue and queue thresholds'),
    'period_end_inferred': (False, 'the period end was derived from a quarter label and the learned year-end'),
    # Set by the finalize content audit (tasks_financials). Hard, so every
    # needs_review() recompute keeps them in the review queue: while only a
    # wrapper counted them, the hunter's and reclassify's recomputes cleared
    # needs_review on flagged rows (2026-09-28 review).
    'content_audit_failed': (True, 'the content audit found no statement or MD&A headings; held at finalize '
                                   '(Document kept), only flagged by a relabel'),
    'content_kind_mismatch': (True, 'the text reads as the other filing kind than the row claims'),
    # Set by finalize's cover read since 2026-12-11; until then it raised
    # content_kind_mismatch, whose description sent the reviewer to the
    # text (of the 75 processed rows flagged on 2026-12-09, none read a
    # family mismatch and 57 were this).
    'cover_period_conflict': (True, "the cover names a period the row's kind cannot have (a year on an interim "
                                    "row, a quarter on an annual one): the kind or the period is wrong"),
    # Set by finalize's cover read (core/year_end_change.py). Hard, and kept
    # by every recompute: the hunt state was changed on the strength of one
    # cover, or a locked year-end stopped it, and a human should look.
    'year_end_changed': (True, "this filing's cover names a change of fiscal year-end; recorded on the hunt state "
                               "(or refused by a locked year-end), review it"),
}
HARD_FLAGS = frozenset(f for f, (hard, _) in FLAG_DESCRIPTIONS.items() if hard)

INTERIM_KINDS = frozenset({'interim_fs', 'interim_mda'})
ANNUAL_KINDS = frozenset({'annual_fs', 'annual_mda', 'annual_report', 'aif'})
FS_KINDS = frozenset({'annual_fs', 'interim_fs'})
MDA_KINDS = frozenset({'annual_mda', 'interim_mda'})

# Days past today a period end may lie: a quarter that just closed is filed
# weeks later, and a label can name the quarter before the statements exist.
FUTURE_GRACE_DAYS = 120


def candidate_flags(verdict: Dict, today: Optional[date] = None) -> List[str]:
    """
    Flags for one classified candidate (the dict classify_candidate returns,
    or a FinancialDocument row read through `row_as_verdict`).
    """
    today = today or date.today()
    flags: List[str] = []
    kind = verdict.get('kind')
    fiscal_year = verdict.get('fiscal_year')
    quarter = verdict.get('fiscal_quarter')
    period_end = verdict.get('period_end')

    if fiscal_year is None:
        flags.append('period_unknown')
    if kind in INTERIM_KINDS and quarter is None:
        flags.append('quarter_unknown' if period_end is None else 'quarter_unresolved')
    if (fiscal_year and fiscal_year > today.year + 1) or (
            period_end and period_end > today + timedelta(days=FUTURE_GRACE_DAYS)):
        flags.append('future_period')
    if verdict.get('period_end_inferred'):
        flags.append('period_end_inferred')
    reasons = ' '.join(verdict.get('score_reasons') or [])
    if '(from row/heading)' in reasons:
        flags.append('kind_from_context')
    score = verdict.get('score')
    if score is not None and score < 70:
        flags.append('low_score')
    return flags


# error_message prefixes of archived rows that are not a filing in their own
# right: a transcript or ESTMA statement (reclassify_financial_documents), a
# French twin (fix_financial_document_kinds), the same PDF at a second address
# (archive_same_documents). They take no part in the duplicate check: every
# English Wallbridge filing was flagged against its archived French twin, and
# every Equinox statement against the call transcript beside it (2026-09-29).
SAME_DOCUMENT_PREFIX = 'same document as #'
NOT_A_FILING_PREFIXES = ('the parser reads it as a non-filing', 'French twin of an English filing',
                         SAME_DOCUMENT_PREFIX)


def is_not_a_filing(row) -> bool:
    return row.status == 'archived' and (getattr(row, 'error_message', '') or '').startswith(
        NOT_A_FILING_PREFIXES)


def duplicate_period_flags(rows: Iterable) -> Dict[int, List[str]]:
    """
    {row_id: ['duplicate_period']} for rows of ONE company that claim the
    same period for the same kind. Rows lacking a year are ignored: they
    already carry period_unknown, and so are rejected rows and archived
    non-filings (is_not_a_filing). Rows have .id, .doc_kind, .fiscal_year,
    .fiscal_quarter, .period_end, .status, .error_message.

    Two rows that both carry a period end are duplicates only when the ends
    match. Keyed on (kind, year, quarter) alone, rows whose quarter was not
    yet resolvable collided across the whole year: Midland's MD&As for March,
    June and September 2025 all read (interim_mda, 2025, None). That was the
    largest source of review flags, 1,037 of ~1,253 (2026-09-28). A row with
    no period end still collides with any row of its kind, year and quarter.
    """
    groups: Dict[Tuple, List] = {}
    for r in rows:
        if r.fiscal_year is None or r.status == 'rejected' or is_not_a_filing(r):
            continue
        groups.setdefault((r.doc_kind, r.fiscal_year, r.fiscal_quarter), []).append(r)
    out: Dict[int, List[str]] = {}
    for members in groups.values():
        undated = [r for r in members if getattr(r, 'period_end', None) is None]
        by_end: Dict = {}
        for r in members:
            if getattr(r, 'period_end', None) is not None:
                by_end.setdefault(r.period_end, []).append(r)
        clashing = [r for same in by_end.values() if len(same) > 1 for r in same]
        if undated and len(members) > 1:
            clashing = members
        for r in clashing:
            out[r.id] = ['duplicate_period']
    return out


# How far along a row is; the one furthest along is kept of a same-document
# pair. A failed row ranks below a discovered one: the discovered copy will
# be queued on the next visit, the failed one only by hand, and the archive
# reason is not one a replay undoes (code review, 2026-09-30).
_STATUS_RANK = {'processed': 0, 'queued': 1, 'discovered': 2, 'failed': 3, 'archived': 4}


def same_document_ids(rows: Iterable) -> Dict[int, int]:
    """
    {row_id: kept_row_id} for rows of ONE company that are one PDF linked at
    two addresses: the same kind, the same period claim and the same file
    name. New Pacific links every filing with and without 'www.', Latin
    Metals and Metallic Minerals the same file from two folders (2026-09-29).
    The file name alone is not enough: Tinka posts 'TKMDAMar31.pdf' every
    year. Kept: the row furthest along, then the oldest. Rows also need
    .canonical_url.
    """
    groups: Dict[Tuple, List] = {}
    for r in rows:
        if r.fiscal_year is None or r.status == 'rejected' or is_not_a_filing(r):
            continue
        name = unquote(urlparse(r.canonical_url or '').path.rsplit('/', 1)[-1]).lower()
        if name:
            groups.setdefault((r.doc_kind, r.fiscal_year, r.fiscal_quarter, r.period_end, name), []).append(r)
    out: Dict[int, int] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        keep = min(members, key=lambda r: (_STATUS_RANK.get(r.status, 5), r.id))
        for r in members:
            if r is not keep:
                out[r.id] = keep.id
    return out


def content_includes_mda(doc_kind: str, sections_indexed: Iterable[str]) -> bool:
    """
    True when a processed statements document is plainly statements AND
    MD&A by its classified sections: all three primary statements and at
    least MDA_TYPES_FOR_COMBINED distinct MD&A section types. Amarc's
    'Financial Report' PDFs (#1961-1969, 7-9 MD&A types) and Dynasty's
    (#2825, #2827, 7) were combined files the link could not show; plain
    statements reach 3-4 MD&A-looking types from their notes (capital
    management, related parties, subsequent events).
    """
    types = set(sections_indexed or [])
    return (doc_kind in FS_KINDS
            and {'balance_sheet', 'income_statement', 'cash_flow'} <= types
            and len({t for t in types if t.startswith('mda_')}) >= MDA_TYPES_FOR_COMBINED)


MDA_TYPES_FOR_COMBINED = 6

# A classification_reasons entry that marks a row fixed by hand (by an admin
# or a remediation command). `reclassify_financial_documents` leaves such a
# row's kind, period and includes_mda alone: re-reading the link would undo
# a fix the link cannot justify, like Scottie's swapped 'FS' and 'MDA' links.
HAND_FIXED_MARK = 'classification fixed by hand'


def is_hand_fixed(classification_reasons) -> bool:
    return any(str(r).startswith(HAND_FIXED_MARK) for r in (classification_reasons or []))


# The classification_reasons entry read_financial_covers writes when it takes
# a row's kind and period from the PDF's own first pages. The link could not
# say (Kirkland Lake's hashed Wix filenames, Lahontan's numbered uploads), so
# a replay keeps what the cover said, as for a hand fix.
COVER_READ_MARK = 'period read from the cover'


def is_cover_read(classification_reasons) -> bool:
    return any(str(r).startswith(COVER_READ_MARK) for r in (classification_reasons or []))


def year_end_conflict_flags(rows: Iterable, fye_month: Optional[int],
                            locked: bool = False, calendar=None) -> Dict[int, List[str]]:
    """
    Annual filings whose (non-inferred) period end is not in the year-end
    month in force for their date. With a recorded change of year-end
    (`calendar`, a FiscalCalendar), a filing on or before the change is
    held to the previous year-end. With a year-end a human locked and no
    change recorded, annual filings ending before the first one in its
    month are taken as pre-change rather than conflicts.
    """
    out: Dict[int, List[str]] = {}
    if not fye_month:
        return out
    # An AIF or glossy annual report carries a filing date, not a period end.
    dated = [r for r in rows if r.doc_kind in ('annual_fs', 'annual_mda') and r.period_end
             and not r.period_end_inferred]
    since = min((r.period_end for r in dated if r.period_end.month == fye_month and r.status != 'rejected'),
                default=None) if locked and not (calendar and calendar.changed) else None
    for r in dated:
        expected = calendar.at(r.period_end)[0] if calendar and calendar.changed else fye_month
        if r.period_end.month != expected and not (since and r.period_end < since):
            out[r.id] = ['year_end_conflict']
    return out


def section_flags(doc_kind: str, ranges: Sequence[Dict], chunk_count: int) -> List[str]:
    """Flags for a processed document from its classified section ranges."""
    types = {r['section_type'] for r in ranges}
    flags: List[str] = []
    if doc_kind in FS_KINDS and not ({'balance_sheet', 'income_statement', 'cash_flow'} <= types):
        flags.append('sections_incomplete')
    if doc_kind in MDA_KINDS and len({t for t in types if t.startswith('mda_')}) < 3:
        flags.append('sections_incomplete')
    unclassified = sum(
        r['last_chunk_index'] - r['first_chunk_index'] + 1
        for r in ranges if r['section_type'] in ('front_matter', 'unclassified')
    )
    if chunk_count and unclassified / chunk_count > 0.5:
        flags.append('mostly_unclassified')
    return flags


def merge_flags(*lists: Iterable[str]) -> List[str]:
    seen, out = set(), []
    for lst in lists:
        for f in lst or []:
            if f not in seen:
                seen.add(f)
                out.append(f)
    return out


def needs_review(flags: Iterable[str], reviewed: Iterable[str] = ()) -> bool:
    """
    A hard flag is set that no reviewer has cleared on this row. `reviewed`
    is the row's reviewed_flags: what a superuser marked as seen and fine
    (a real year-end change, a genuine amended filing). A cleared flag stays
    cleared through every recompute; a new hard flag still asks.
    """
    cleared = set(reviewed or ())
    return any(f in HARD_FLAGS and f not in cleared for f in flags or ())


def row_as_verdict(row) -> Dict:
    """A FinancialDocument row in the shape candidate_flags() reads."""
    return {
        'kind': row.doc_kind,
        'fiscal_year': row.fiscal_year,
        'fiscal_quarter': row.fiscal_quarter,
        'period_end': row.period_end,
        'period_end_inferred': row.period_end_inferred,
        'score': row.classification_score,
        'score_reasons': row.classification_reasons,
    }


def repro_line(company_name: str, flags: Iterable[str], text: str, url: str,
               context: str, fye_month: Optional[int], fye_day: Optional[int],
               kind: Optional[str], fiscal_year, quarter, period_end) -> str:
    """
    One log line holding everything needed to reproduce a classification:
    paste the three strings into a test case, or into
    `financial_quirks --export-cases`, and the parser can be worked on
    without visiting the site again.
    """
    return (
        f"[QUIRK] {company_name} | {','.join(flags)} | got kind={kind} fy={fiscal_year} "
        f"q={quarter} pe={period_end} | fye={fye_month}/{fye_day} | "
        f"text={text!r} | url={url!r} | context={context[:200]!r}"
    )


def case_from_row(row, fye_month: Optional[int], fye_day: Optional[int]) -> Dict:
    """A test-case record for core/test_data/financial_hunter_cases.json."""
    return {
        'company': row.company.name,
        'financial_document_id': row.id,
        'flags': list(row.review_flags or []),
        'text': row.link_text,
        'url': row.source_url,
        'context': row.context_text,
        'fye_month': fye_month,
        'fye_day': fye_day,
        'on_financials_page': 'on a financials page' in ' '.join(row.classification_reasons or []),
        # Filled with what the parser said; a human corrects these and sets
        # verified=true, after which the data-driven test enforces them.
        'expected': {
            'kind': row.doc_kind,
            'fiscal_year': row.fiscal_year,
            'fiscal_quarter': row.fiscal_quarter,
            'period_end': row.period_end.isoformat() if row.period_end else None,
        },
        'verified': False,
        'note': '',
    }
