"""
What kind of document an overnight technical-report ingestion really is,
named by Jev for the morning audit (verify_overnight_technical_ingestions_task).

The audit's regexes know one non-report class, the announcement, and act only
at 50 chunks or fewer. On 2026-09-28 the 331 technical documents on file still
held Wallbridge's ESG report (56 chunks), an Arizona Geological Survey paper
(179), a Nalcor gas-well report (646), two labelled figure PDFs (1 and 2
chunks) that clear the 200-character image floor, three decks and the text of
NI 43-101 itself. The survey probe (60 real documents) put all 26 non-reports
in the right class with p(technical_report) <= 0.13, and 30 of 31 genuine
reports at p >= 0.90, including OCR-damaged, glyph-coded and consultant-
letterhead openings. The one miss, Dakota Gold's S-K 1300 report behind an
8-K cover (3369), came back financial_filing 0.54 / technical_report 0.45: a
review case, never a revert.

With this module's wording, the sweep of all 331 documents on 2026-09-28
(manage.py jev_tech_doc_sweep) kept 310 at p >= 0.90, would revert 14 (the
releases, decks and figures 440, 751, 1004-1006, 1573, 1813, 1893, 2343,
2347-2349, 3499 and 3506, all at p <= 0.08) and listed 7 for review (ESG
3411, AZGS 3510, Nalcor 3770, the NI 43-101 instrument 2380, Cameco 3432,
Scottie 3354, Dakota 3369 at 0.36). No genuine report fell below 0.90 except
Dakota.

One Choice over the document's first two chunks, its filename, chunk count
and company. ``decide()`` turns the answer into keep / review / revert with
thresholds from settings.JEV:

    p(technical_report) >= TECH_DOC_KEEP                    keep
    answer 'other', or REVERT < p < KEEP                    review
    p <= TECH_DOC_REVERT, a news release, deck or figure,   revert, but only
      <= 50 chunks, no report structure on the first page     with AUTO_REVERT
    p <= TECH_DOC_REVERT otherwise                          review
    Jev unavailable                                          no opinion

A revert cancels the job, and a cancelled URL never re-queues, so a wrong one
is permanent: AUTO_REVERT is False by default and the verdicts only feed the
review list until a log-only period has run clean. Assessment reports and
historical operator reports are a policy question (are they wanted in the
corpus?), not a classification one, so that class is listed and never
reverted.
"""
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import unquote, urlparse

from django.conf import settings

from core import jev

# The regex audit reads text[:3000] of the first chunk; the probe used the same
# cap per chunk and stayed at 1.1k-4k input tokens a call.
MAX_CHUNK_CHARS = 3000

REPORT = 'technical_report'

# Rubric wording from the 2026-09-28 probe, which named every non-report in the
# sample. The inclusions matter as much as the definitions: releases and decks
# routinely quote a qualified person or a study's numbers, and real reports
# open on letterhead, a table of contents or an 8-K cover.
DOCUMENT_KINDS = {
    REPORT: (
        'A technical report on a mineral property or project: an NI 43-101 technical report, an S-K 1300 '
        'technical report summary or initial assessment, a JORC or other independent technical report, a '
        'mineral resource or reserve estimate report, a preliminary economic assessment, pre-feasibility or '
        'feasibility study, or an independent technical review or summary report. Amended, updated and older '
        'historical reports of these kinds count, and so does one written for an earlier owner or a partner. '
        'Consultant letterhead, a cover page, a table of contents, qualified-person certificates or a '
        'securities-filing cover form that attaches such a report do not change the answer.'
    ),
    'news_release': (
        'A news or press release, including one that announces study results, a resource estimate or the '
        'filing of a technical report, and one that names its qualified person.'
    ),
    'presentation_or_factsheet': (
        'A corporate, investor, technical or conference presentation, slide deck, webinar, fact sheet or '
        'brochure, including one that summarises a resource estimate or an economic study.'
    ),
    'map_or_figure': (
        'A map, figure, drill plan, cross-section, long section, collar list or table of results, with little '
        'text beyond labels and a legend.'
    ),
    'esg_or_sustainability': 'An ESG, sustainability, climate, ESTMA or community report.',
    'financial_filing': (
        'Financial statements, MD&A, an annual information form, an annual or quarterly report, a 10-K, 20-F '
        'or 40-F, a management information circular or an offering document.'
    ),
    'government_or_academic': (
        'A government, regulator or geological-survey publication, a regulation or standard (including the '
        'text of NI 43-101 itself), an academic paper or thesis, or an oil, gas or water well report.'
    ),
    # Worded as "a season's work ... even when a consultant prepared it" because
    # the plainer "exploration work filed for assessment credit" left Scottie's
    # consultant-prepared 2020 report (3354) at technical_report 0.77; this
    # moved it to 0.78 assessment, with the 1987 Kilborn study, the 2004 and
    # 2008 reports and Lara's 2004 summary still read as technical reports.
    'assessment_or_historic_report': (
        "An assessment report: a report of a season's exploration work on claims (drilling, geological, "
        'geochemical or geophysical surveys), written for the claim holder to file with a government for '
        'assessment credit rather than as an NI 43-101 report, even when a consultant prepared it. Or a mine '
        "operator's own historical report on a mine's operations, production or closure."
    ),
    'other': 'Any other kind of document, or text too damaged to tell.',
}

DOCUMENT_KIND_INSTRUCTIONS = (
    "What kind of document is this? Judge from `first_chunk` and `second_chunk`, the opening text of the "
    "document as extracted from a PDF (layout and word order may be damaged; [image] marks a picture), "
    "together with `filename`. A technical report often opens with consultant letterhead, a cover page, a "
    "table of contents or qualified-person certificates before its title."
)

# Short, prose-light documents whose wrong ingestion is unambiguous: all 15 of
# these in the probe sat at p <= 0.13, and a release or a deck belongs to the
# news or presentation pipelines, which cover it separately.
REVERTIBLE_KINDS = frozenset({'news_release', 'presentation_or_factsheet', 'map_or_figure'})
# Whether provincial assessment files (Scottie's 2,995-chunk 2020 report) and
# an operator's closeout report (Cameco's 1999 Contact Lake report under
# Trident) belong in the corpus is the owner's call; the class only names them.
POLICY_KINDS = frozenset({'assessment_or_historic_report'})

_IMAGE_MARKER = re.compile(r'<!--\s*image\s*-->')
# Table-of-contents leaders and table rules ('.......', '|-----|') are most of
# some report openings and carry nothing.
_LEADERS = re.compile(r'([._\-=])\1{3,}')
_WHITESPACE = re.compile(r'\s+')


def clean_chunk(text: str) -> str:
    text = _IMAGE_MARKER.sub('[image]', text or '')
    text = _LEADERS.sub(r'\1\1\1', text)
    return _WHITESPACE.sub(' ', text).strip()[:MAX_CHUNK_CHARS]


def filename_of(url: str) -> str:
    """Last path segment of the URL, unquoted, without the query string."""
    return unquote(urlparse(url or '').path.rsplit('/', 1)[-1])


def questions():
    """Fresh question objects each call; the SDK types are cheap to build."""
    from typesafe_sdk import Choice
    return {'document_kind': Choice(instructions=DOCUMENT_KIND_INSTRUCTIONS, criteria=dict(DOCUMENT_KINDS))}


def build_state(company_name: str, file_url: str, chunk_count: int, first_chunk: str,
                second_chunk: str = '') -> dict:
    return {
        'company': (company_name or '').strip() or 'the company',
        'filename': filename_of(file_url),
        'chunk_count': int(chunk_count),
        'first_chunk': clean_chunk(first_chunk),
        'second_chunk': clean_chunk(second_chunk),
    }


@dataclass
class TechDocAssessment:
    kind: str                   # key of DOCUMENT_KINDS
    confidence: float           # peakedness of the Choice distribution, 0..1
    p_report: float             # probability of 'technical_report', 0..1
    probabilities: dict = field(default_factory=dict)
    model: str = ''
    input_tokens: int = 0

    def as_dict(self) -> dict:
        return {
            'kind': self.kind,
            'confidence': round(self.confidence, 3),
            'p_technical_report': round(self.p_report, 3),
            'probabilities': {k: round(v, 3) for k, v in sorted(
                self.probabilities.items(), key=lambda kv: -kv[1]) if v >= 0.005},
            'model': self.model,
        }

    def describe(self) -> str:
        probs = ', '.join(f'{k} {v:.2f}' for k, v in sorted(
            self.probabilities.items(), key=lambda kv: -kv[1]) if v >= 0.005)
        return (f'{self.kind} conf={self.confidence:.2f} '
                f'p(technical_report)={self.p_report:.2f} [{probs}]')


def assess(company_name: str, file_url: str, chunk_count: int, first_chunk: str,
           second_chunk: str = '') -> Optional[TechDocAssessment]:
    """Ask Jev about one document. None when Jev is off or the call failed."""
    if not jev.is_enabled() or jev.breaker_open():
        return None
    try:
        qs = questions()
    except ImportError as exc:
        jev.logger.warning("Jev unavailable: %s", exc)
        return None
    state = build_state(company_name, file_url, chunk_count, first_chunk, second_chunk)
    response = jev.ask(state, qs, purpose='tech_doc_kind')
    if response is None:
        return None
    try:
        choice = response.answers['document_kind']
        probabilities = {str(k): float(v) for k, v in dict(choice.probabilities).items()}
        return TechDocAssessment(
            kind=str(choice.choice),
            confidence=float(choice.confidence),
            p_report=probabilities.get(REPORT, 0.0),
            probabilities=probabilities,
            model=str(response.model),
            input_tokens=int(getattr(response.usage, 'input_tokens', 0) or 0),
        )
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        jev.logger.warning("Jev document-kind answer unreadable: %s: %s", type(exc).__name__, exc)
        return None


def thresholds() -> tuple[float, float, bool]:
    """(keep_at, revert_at, auto_revert) from settings.JEV."""
    conf = getattr(settings, 'JEV', {})
    return (
        float(conf.get('TECH_DOC_KEEP', 0.80)),
        float(conf.get('TECH_DOC_REVERT', 0.20)),
        bool(conf.get('TECH_DOC_AUTO_REVERT', False)),
    )


@dataclass
class TechDocVerdict:
    action: str                 # 'keep' | 'review' | 'revert' | 'none' (Jev had no opinion)
    reason: str
    would_revert: bool = False  # every revert condition held; AUTO_REVERT decides whether it happens


def decide(assessment: Optional[TechDocAssessment], chunk_count: int, *,
           max_revert_chunks: int = 50, report_structure: bool = False) -> TechDocVerdict:
    """
    What the audit does with Jev's answer. `report_structure` is True when the
    first chunk carries a title-page block, contents page or QP certificate
    (tasks._REPORT_STRUCTURE): no release, deck or figure among the 331
    documents on file did, so it vetoes a revert and costs no catch.
    """
    if assessment is None:
        return TechDocVerdict('none', 'Jev unavailable')
    keep_at, revert_at, auto_revert = thresholds()
    a = assessment
    p = a.p_report
    if p >= keep_at:
        return TechDocVerdict('keep', f'Jev: technical report, p={p:.2f}')
    named = f'Jev names it {a.kind} (conf {a.confidence:.2f}, p(technical_report)={p:.2f})'
    if a.kind == 'other':
        return TechDocVerdict('review', f'{named}: no listed kind fits')
    if p > revert_at:
        return TechDocVerdict('review', f'{named}: unsure whether it is a technical report')
    # Top answer technical_report yet p <= revert_at: the mass is spread thin
    # over several classes, which says Jev cannot tell, not that it is a
    # non-report. Never seen in the 331-document sweep; listed if it happens.
    if a.kind == REPORT:
        return TechDocVerdict('review', f'{named}: top answer, but spread across classes')
    if a.kind in POLICY_KINDS:
        return TechDocVerdict('review', f'{named}: a policy class, listed and never reverted')
    if a.kind not in REVERTIBLE_KINDS:
        return TechDocVerdict('review', f'{named}: this class is listed, never reverted')
    if chunk_count > max_revert_chunks:
        return TechDocVerdict('review', f'{named}: {chunk_count} chunks, too long to revert')
    if report_structure:
        return TechDocVerdict('review', f'{named}: but its first chunk has report structure')
    if not auto_revert:
        return TechDocVerdict('review', f'{named}: would revert (log-only period)', would_revert=True)
    return TechDocVerdict('revert', named, would_revert=True)
