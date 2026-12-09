"""
Jev as the tie-breaker of the financial finalize audit (2026-12-08, the Jev
audit's document-kind item).

financial_sections.audit_document reads a processed filing's headings and
statement tables. When it finds the other family than the catalogue row
claims (an MD&A catalogued as statements, or the reverse) it flags
content_kind_mismatch for a person and keeps the row as catalogued. Only
then is Jev asked, once, what the document is: one Choice over its first two
chunks (tech_doc_decisions' cleaning), its filename and the company.

    Jev reads the other family at >= JEV['FIN_REKIND_MIN'] (0.90)
        the row takes the other kind (annual/interim kept) and is classified
        and indexed as that; the flag is not raised
    Jev reads a news release or a presentation at >= JEV['FIN_NOT_A_FILING_MIN'] (0.95)
        the row is held as the audit holds a non-filing
    otherwise, or Jev unavailable
        the flag, as before

Calibrated on production on 2026-12-08 (c:/tmp/decisions/jev_audit_2026_12_08/
fin_audit_replay.py, fin_audit_split.py): of 23 rows the audit read as the
other family, Jev read the other family on 22 (20 at 0.9 or more: San
Lorenzo's ten MD&As linked as statements, Domestic Metals' seven MD&As behind
"Download FS" buttons, Outcrop's swapped buttons, Globex's and Lode's
statements linked as MD&As) and the 23rd, Adyton's "Filing of Financial
Statements and MD&A" announcement processed as interim statements, as a news
release at 0.99. On 300 processed filings the audit and the link agreed on,
Jev read the catalogued family on 293 and a release or a presentation on
none. Not used to rescue a held filing: the three held rows Jev read as the
filing claimed (Pirate Gold's Q3 pair, Altius's Q1 2025) hold glyph-coded
text, strings of digits, and Jev was reading the filename.
"""
from dataclasses import dataclass
from typing import Optional

from django.conf import settings

from core import jev
from core.tech_doc_decisions import clean_chunk, filename_of

KINDS = {
    'financial_statements': (
        "A company's financial statements, annual (audited) or interim (condensed, unaudited): a statement of "
        "financial position or balance sheet, statements of loss and comprehensive loss, cash flows and changes "
        "in equity, with their notes; an auditor's report or a notice that the interim statements were not "
        "reviewed by the auditor often comes first."
    ),
    'mda': (
        "A management's discussion and analysis (MD&A) of the company's financial condition and results, "
        "annual or interim, including one that also holds a quarterly highlights table."
    ),
    'annual_report': (
        "An annual report to shareholders that contains both the MD&A and the financial statements, or a "
        "glossy annual report with a letter to shareholders."
    ),
    'aif_or_circular': (
        "An annual information form, a management information circular, a notice of meeting, a form of proxy, "
        "or a 10-K, 20-F or 40-F cover form."
    ),
    'news_release': "A news or press release, including one that reports quarterly or annual results.",
    'presentation': "A corporate or investor presentation, slide deck or fact sheet.",
    'technical_report': "A technical report, resource estimate or economic study on a mineral project.",
    'other': "Any other document, or text too damaged to tell.",
}
INSTRUCTIONS = ("What kind of document is this? Judge from `first_chunk` and `second_chunk`, the opening text "
                "of the document as extracted from a PDF (layout and word order may be damaged; [image] marks a "
                "picture), together with `filename`. Financial statements often open with a cover page, a "
                "notice to reader or an auditor's report before the statements.")

FAMILY = {'annual_fs': 'financial_statements', 'interim_fs': 'financial_statements',
          'annual_mda': 'mda', 'interim_mda': 'mda'}
OTHER_KIND = {'annual_fs': 'annual_mda', 'annual_mda': 'annual_fs',
              'interim_fs': 'interim_mda', 'interim_mda': 'interim_fs'}
NOT_A_FILING = frozenset({'news_release', 'presentation'})

# The classification_reasons entry of a row re-kinded from its text. A
# catalogue replay (reclassify_financial_documents) keeps such a row's kind,
# as it keeps a hand fix or a cover read: its link names the other family.
CONTENT_KIND_MARK = 'kind read from the text'


@dataclass
class Decision:
    action: str          # 'rekind', 'hold' or '' (leave the audit's flag)
    kind: str = ''       # the new doc_kind for 'rekind'
    reason: str = ''


def _conf(key: str, default: float) -> float:
    return float(getattr(settings, 'JEV', {}).get(key, default))


def assess(company_label: str, file_url: str, first_chunk: str, second_chunk: str = '') -> Optional[tuple]:
    """(choice, confidence) for one document; None when Jev is off or gave no answer."""
    if not jev.is_enabled() or jev.breaker_open():
        return None
    try:
        from typesafe_sdk import Choice
    except ImportError:
        return None
    state = {'company': company_label or 'the company', 'filename': filename_of(file_url),
             'first_chunk': clean_chunk(first_chunk), 'second_chunk': clean_chunk(second_chunk)}
    response = jev.ask(state, {'document_kind': Choice(instructions=INSTRUCTIONS, criteria=dict(KINDS))},
                       purpose='fin_content_kind')
    try:
        answer = response.answers['document_kind'] if response is not None else None
        if answer is None or str(answer.choice) not in KINDS:
            return None
        return str(answer.choice), float(answer.confidence)
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def decide(doc_kind: str, assessment: Optional[tuple]) -> Decision:
    """What to do with a row the audit read as the other family."""
    if not assessment or doc_kind not in OTHER_KIND:
        return Decision('')
    choice, confidence = assessment
    other = OTHER_KIND[doc_kind]
    if choice == FAMILY[other] and confidence >= _conf('FIN_REKIND_MIN', 0.90):
        return Decision('rekind', other, f'{CONTENT_KIND_MARK}: Jev reads {choice} at {confidence:.2f}, '
                                         f'catalogued {doc_kind}')
    if choice in NOT_A_FILING and confidence >= _conf('FIN_NOT_A_FILING_MIN', 0.95):
        return Decision('hold', reason=f'Jev reads the text as a {choice.replace("_", " ")} at {confidence:.2f}')
    return Decision('')


def is_content_kinded(classification_reasons) -> bool:
    return any(str(r).startswith(CONTENT_KIND_MARK) for r in (classification_reasons or []))
