"""
The one place that decides what metadata a document chunk carries in ChromaDB.

Two writers upsert document chunks into the `document_chunks` collection:
`manage.py reindex_chroma` (and the hourly reconcile task that wraps it) for
anything missing from the index, and the financial-document finalize task,
which re-upserts a document's chunks once their sections are classified so
the section metadata is present even if the reconcile got there first.
Both build their payload here, so a filter that works on one is guaranteed
to work on the other.

Keys every chunk carries: document_id, chunk_index, company, company_id,
document_type, document_date, document_title. Optional: project_id,
page_number, section_title. Financial documents add doc_kind, fiscal_year,
fiscal_quarter, period_end and section_type — the last from the
FinancialDocumentSection ranges, so a where-filter such as
{"section_type": "cash_flow"} scopes a query to one statement.
"""

from typing import Dict, Iterable, List, Optional


def financial_metadata(fin, section_type: Optional[str] = None) -> Dict:
    """Extra keys for a chunk of a FinancialDocument. Chroma rejects None."""
    meta: Dict = {'doc_kind': fin.doc_kind}
    if fin.fiscal_year:
        meta['fiscal_year'] = fin.fiscal_year
    if fin.fiscal_quarter:
        meta['fiscal_quarter'] = fin.fiscal_quarter
    if fin.period_end:
        meta['period_end'] = fin.period_end.isoformat()
    if section_type:
        meta['section_type'] = section_type
    return meta


def document_chunk_metadata(chunk, doc, fin=None,
                            section_by_index: Optional[Dict[int, str]] = None) -> Dict:
    """Metadata for one DocumentChunk. `fin` is the FinancialDocument, if any."""
    meta = {
        'document_id': doc.id,
        'chunk_index': chunk.chunk_index,
        'company': doc.company.name,
        # company_id was missing from the original write path, which forced
        # every filtered search to string-match on name.
        'company_id': doc.company_id,
        'document_type': doc.document_type,
        'document_date': str(doc.document_date),
        'document_title': (doc.title or '')[:100],
    }
    if doc.project_id:
        meta['project_id'] = doc.project_id
    if chunk.page_number is not None:
        meta['page_number'] = chunk.page_number
    if chunk.section_title:
        meta['section_title'] = chunk.section_title[:200]
    if fin is not None:
        section_type = (section_by_index or {}).get(chunk.chunk_index)
        meta.update(financial_metadata(fin, section_type))
    return meta


def build_document_payload(chunks: Iterable, fin_by_document: Optional[Dict[int, object]] = None,
                           sections_by_document: Optional[Dict[int, Dict[int, str]]] = None) -> Dict:
    """
    ids/documents/metadatas for a batch of DocumentChunk rows.

    Rows must have `document` and `document.company` selected. Rows with no
    text are skipped: Chroma refuses an empty document.
    """
    ids: List[str] = []
    documents: List[str] = []
    metadatas: List[Dict] = []
    fin_by_document = fin_by_document or {}
    sections_by_document = sections_by_document or {}
    for chunk in chunks:
        if not chunk.text or not chunk.chroma_id:
            continue
        doc = chunk.document
        fin = fin_by_document.get(doc.id)
        ids.append(chunk.chroma_id)
        documents.append(chunk.text)
        metadatas.append(document_chunk_metadata(
            chunk, doc, fin, sections_by_document.get(doc.id)))
    return {'ids': ids, 'documents': documents, 'metadatas': metadatas}


def load_financial_context(document_ids: Iterable[int]):
    """
    (fin_by_document, sections_by_document) for a set of Document ids, in
    two queries. Imported lazily so this module stays importable without
    Django configured.
    """
    from core.financial_sections import section_map
    from core.models import FinancialDocument, FinancialDocumentSection

    document_ids = list(document_ids)
    fins = list(FinancialDocument.objects.filter(document_id__in=document_ids))
    fin_by_document = {f.document_id: f for f in fins}
    sections_by_document: Dict[int, Dict[int, str]] = {}
    if fins:
        by_fin: Dict[int, List[Dict]] = {}
        rows = FinancialDocumentSection.objects.filter(
            financial_document_id__in=[f.id for f in fins]
        ).values('financial_document_id', 'section_type', 'first_chunk_index', 'last_chunk_index')
        for row in rows:
            by_fin.setdefault(row['financial_document_id'], []).append(row)
        for f in fins:
            sections_by_document[f.document_id] = section_map(by_fin.get(f.id, []))
    return fin_by_document, sections_by_document
