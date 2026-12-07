"""
NI 43-101 Reports MCP Server
=============================

Gives the AI assistant direct access to NI 43-101 technical mining reports that
are already stored in the platform's two databases, removing the previous
limitation of only being able to process reports supplied as direct URLs.

Three tools are exposed:

1. ``reports_vector_search``    - Semantic search over the ChromaDB vector store
                                  (the ``document_chunks`` collection).
2. ``reports_search_technical`` - Structured search over the PostgreSQL
                                  ``documents`` table (Django ORM, parameterized).
3. ``reports_get_content``      - Fetch the full content or an accessible URL for
                                  a specific report given its document identifier.

Design notes
------------
* Tool 2 deliberately uses a *structured*, parameterized search interface (Django
  ORM) rather than a raw-SQL passthrough. Executing LLM-generated SQL would be a
  SQL-injection / data-exfiltration risk and would break the platform's
  parameterized-query security posture (see CLAUDE.md "Security Summary").
* All three tools respect the ``Document.is_public`` flag: non-staff users only
  ever see public documents. Staff / superusers see everything.
* Tools 1 and 2 return ``document_id`` values that can be fed straight into
  Tool 3 (``reports_get_content``).
"""

import logging
from datetime import datetime, date
from typing import Dict, List, Optional

from core.models import Document, DocumentChunk
from .base import BaseMCPServer
from .data_filter import page_of, source_block
from .rag_utils import RAGManager

logger = logging.getLogger(__name__)

# Document types that count as "technical reports" for the structured search.
# 'pea' and 'technical_report' since 2026-11-30: the 34 PEAs on file were in
# no catalogue Socrates could list.
TECHNICAL_REPORT_TYPES = ['ni43101', 'pea', 'technical_report', 'mda', 'annual_report', 'financial_stmt']

# How many characters of reconstructed text to return by default in Tool 3.
DEFAULT_MAX_CONTENT_CHARS = 50_000


class NI43101ReportsServer(BaseMCPServer):
    """MCP server exposing database-access tools for stored NI 43-101 reports."""

    def __init__(self, company_id: int = None, user=None):
        super().__init__(company_id=company_id, user=user)
        # RAGManager is relatively heavy (ChromaDB client + embedding fn); only
        # instantiate it when a vector search is actually requested.
        self._rag_manager: Optional[RAGManager] = None

    def _register_tools(self):
        """Required by BaseMCPServer. Tools are returned via get_tool_definitions()."""
        pass

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    @property
    def rag_manager(self) -> RAGManager:
        """Lazily fetch the RAG manager so non-vector tools stay lightweight."""
        if self._rag_manager is None:
            from .rag_utils import get_rag_manager
            self._rag_manager = get_rag_manager()
        return self._rag_manager

    @property
    def _is_staff(self) -> bool:
        """True when the requesting user may see non-public documents."""
        return bool(self.user and (self.user.is_staff or self.user.is_superuser))

    def _visible_documents(self):
        """Base Document queryset filtered by the requesting user's access level."""
        qs = Document.objects.all()
        if not self._is_staff:
            qs = qs.filter(is_public=True)
        return qs

    @staticmethod
    def _parse_date(value: str, field_name: str) -> Optional[date]:
        """Parse a YYYY-MM-DD string, raising a ValueError with a clear message."""
        if not value:
            return None
        try:
            return datetime.strptime(value.strip(), '%Y-%m-%d').date()
        except ValueError:
            raise ValueError(f"{field_name} must be in YYYY-MM-DD format, got '{value}'")

    @staticmethod
    def _detect_format(url: str) -> str:
        """Infer a document format from a URL's file extension."""
        if not url:
            return 'unknown'
        lowered = url.split('?')[0].lower()
        if lowered.endswith('.pdf'):
            return 'pdf'
        if lowered.endswith(('.htm', '.html')):
            return 'html'
        if lowered.endswith(('.txt', '.text')):
            return 'text'
        if lowered.endswith(('.doc', '.docx')):
            return 'word'
        return 'unknown'

    @staticmethod
    def _relevance_score(result: Dict) -> Optional[float]:
        """
        Extract a single relevance score from a hybrid-search result.

        search_documents() may attach a cross-encoder 'rerank_score', a fused
        'rrf_score', or a raw vector 'distance' depending on the pipeline stage.
        """
        if result.get('rerank_score') is not None:
            return round(float(result['rerank_score']), 4)
        if result.get('distance') is not None:
            return round(1.0 - float(result['distance']), 4)
        if result.get('rrf_score') is not None:
            return round(float(result['rrf_score']), 4)
        return None

    def _document_summary(self, doc: Document) -> Dict:
        """Standard metadata block for a Document (shared by Tools 2 and 3)."""
        return {
            "document_id": doc.id,
            "title": doc.title,
            "document_type": doc.get_document_type_display(),
            "document_type_code": doc.document_type,
            "document_date": doc.document_date.isoformat() if doc.document_date else None,
            "company": doc.company.name if doc.company_id else None,
            "company_id": doc.company_id,
            "project": doc.project.name if doc.project_id else None,
            "primary_commodity": (
                doc.project.primary_commodity if doc.project_id else None
            ),
            "file_url": doc.file_url,
            "file_format": self._detect_format(doc.file_url),
            "file_size_mb": float(doc.file_size_mb) if doc.file_size_mb else None,
            "is_public": doc.is_public,
        }

    # ------------------------------------------------------------------ #
    # Tool definitions
    # ------------------------------------------------------------------ #

    def get_tool_definitions(self) -> List[Dict]:
        """Return Claude tool schemas for the report-access tools."""
        return self._financial_tool_definitions() + [
            {
                "name": "reports_vector_search",
                "description": (
                    "Semantic (vector) search over stored NI 43-101 technical "
                    "reports in the ChromaDB vector database. Use this when the "
                    "user asks a conceptual question about report contents -- "
                    "resource estimates, drill results, metallurgy, geology, "
                    "mining methods -- and you want the most relevant passages "
                    "ranked by relevance. Returns ranked text chunks with a "
                    "relevance score and full source metadata (title, date, "
                    "company, report type, document_id). The document_id can be "
                    "passed to reports_get_content to retrieve the whole report."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": (
                                "Natural-language search query. Mining "
                                "terminology and company names are supported."
                            ),
                        },
                        "company_name": {
                            "type": "string",
                            "description": (
                                "Optional. Restrict results to one company "
                                "(e.g. 'Aston Bay', '1911 Gold')."
                            ),
                        },
                        "document_type": {
                            "type": "string",
                            "description": (
                                "Optional report-type filter. One of: ni43101, "
                                "presentation, financial_stmt, mda, annual_report, "
                                "factsheet, map, other."
                            ),
                        },
                        "date_from": {
                            "type": "string",
                            "description": "Optional. Earliest report date, YYYY-MM-DD.",
                        },
                        "date_to": {
                            "type": "string",
                            "description": "Optional. Latest report date, YYYY-MM-DD.",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Number of ranked chunks to return (default 5, max 20).",
                            "default": 5,
                        },
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "reports_search_technical",
                "description": (
                    "Structured search over the PostgreSQL 'documents' table for "
                    "company-specific technical reports. Use this when the user "
                    "wants to find or list reports by company, project, date, "
                    "commodity, or report type -- rather than search their text. "
                    "Supports exact and partial (case-insensitive) text matching. "
                    "Returns document identifiers plus metadata; pass a "
                    "document_id to reports_get_content to fetch the report."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {
                            "type": "string",
                            "description": "Optional. Company name to match.",
                        },
                        "project_name": {
                            "type": "string",
                            "description": "Optional. Project name to match.",
                        },
                        "commodity": {
                            "type": "string",
                            "description": (
                                "Optional. Primary commodity of the report's "
                                "project (e.g. 'gold', 'silver', 'copper')."
                            ),
                        },
                        "document_type": {
                            "type": "string",
                            "description": (
                                "Optional. Report type code (e.g. 'ni43101'). "
                                "If omitted, all technical report types are "
                                "searched (NI 43-101, MD&A, annual report, "
                                "financial statements)."
                            ),
                        },
                        "date_from": {
                            "type": "string",
                            "description": "Optional. Earliest report date, YYYY-MM-DD.",
                        },
                        "date_to": {
                            "type": "string",
                            "description": "Optional. Latest report date, YYYY-MM-DD.",
                        },
                        "exact_match": {
                            "type": "boolean",
                            "description": (
                                "If true, company/project names must match "
                                "exactly (case-insensitive). If false (default), "
                                "partial substring matching is used."
                            ),
                            "default": False,
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum results to return (default 20, max 100).",
                            "default": 20,
                        },
                    },
                    "required": [],
                },
            },
            {
                "name": "reports_get_content",
                "description": (
                    "Fetch the actual content of a stored report given its "
                    "document_id (obtained from reports_vector_search or "
                    "reports_search_technical). If the report has been processed "
                    "into the vector database, returns its reconstructed full "
                    "text. If not yet processed, returns an accessible file URL "
                    "and detected format (PDF/HTML/text) that can be passed to "
                    "the document processing tools. Always returns report "
                    "metadata. Handles missing/inaccessible documents gracefully."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "document_id": {
                            "type": "integer",
                            "description": (
                                "The numeric document identifier returned by "
                                "reports_vector_search or reports_search_technical."
                            ),
                        },
                        "include_full_text": {
                            "type": "boolean",
                            "description": (
                                "If true (default), return the reconstructed "
                                "full report text when available. If false, "
                                "return only metadata and the file URL."
                            ),
                            "default": True,
                        },
                        "max_chars": {
                            "type": "integer",
                            "description": (
                                "Maximum characters of report text to return "
                                f"(default {DEFAULT_MAX_CONTENT_CHARS}). Text is "
                                "truncated past this limit."
                            ),
                            "default": DEFAULT_MAX_CONTENT_CHARS,
                        },
                    },
                    "required": ["document_id"],
                },
            },
        ]

    # ------------------------------------------------------------------ #
    # Tool routing
    # ------------------------------------------------------------------ #

    def execute_tool(self, tool_name: str, parameters: Dict) -> Dict:
        """Route a tool call to its handler (called by ClaudeClient)."""
        try:
            if tool_name == "reports_financials_list":
                return self._financials_list(parameters)
            if tool_name == "reports_financials_search":
                return self._financials_search(parameters)
            if tool_name == "reports_vector_search":
                return self._vector_search(parameters)
            if tool_name == "reports_search_technical":
                return self._search_technical(parameters)
            if tool_name == "reports_get_content":
                return self._get_content(parameters)
            return {"error": f"Unknown tool: {tool_name}"}
        except ValueError as e:
            # Predictable input errors (bad dates, etc.) - surface cleanly.
            return {"error": str(e)}
        except Exception as e:
            logger.error("NI43101ReportsServer.%s failed: %s", tool_name, e, exc_info=True)
            return {"error": f"Tool '{tool_name}' failed: {e}"}

    # Alias for any caller that uses handle_tool_call (DocumentSearchServer style).
    handle_tool_call = execute_tool

    # ------------------------------------------------------------------ #
    # Tool 1: Vector database query
    # ------------------------------------------------------------------ #

    def _format_visible_results(
        self, raw_results: List[Dict], max_results: int,
        document_type, date_from, date_to,
    ) -> List[Dict]:
        """Apply access control + type/date post-filters and format hits."""
        # Resolve access control + extra metadata in one batched DB query.
        doc_ids = {
            r.get("metadata", {}).get("document_id")
            for r in raw_results
            if r.get("metadata", {}).get("document_id")
        }
        docs_by_id = {
            d.id: d
            for d in self._visible_documents().filter(id__in=doc_ids).select_related(
                "company", "project"
            )
        }

        formatted: List[Dict] = []
        for result in raw_results:
            meta = result.get("metadata", {}) or {}
            doc = docs_by_id.get(meta.get("document_id"))
            if doc is None:
                # Either not visible to this user, or chunk's document was removed.
                continue

            # Post-filter by report type (one code, or a list of codes).
            if isinstance(document_type, (list, tuple, set, frozenset)):
                if doc.document_type not in document_type:
                    continue
            elif document_type and doc.document_type != document_type:
                continue

            # Post-filter by date range.
            if doc.document_date:
                if date_from and doc.document_date < date_from:
                    continue
                if date_to and doc.document_date > date_to:
                    continue

            formatted.append({
                "rank": len(formatted) + 1,
                "relevance_score": self._relevance_score(result),
                # Quoted report text, delimited as source material (2026-10-24).
                "text": source_block(result.get("text", ""), url=doc.file_url or None, title=doc.title),
                # The passage's page in the PDF, for a receipt's "Open at this
                # page" (chunks processed from 2026-12-07 on carry one).
                **page_of(meta),
                "source": {
                    "document_id": doc.id,
                    "document_title": doc.title,
                    "document_date": (
                        doc.document_date.isoformat() if doc.document_date else None
                    ),
                    "company": doc.company.name if doc.company_id else None,
                    "document_type": doc.get_document_type_display(),
                    # The code, for the chat tier gate: TECHNICAL_REPORT_TYPES
                    # includes the financial filings (tool_gates._is_filing_passage).
                    "document_type_code": doc.document_type,
                    "report_status": "processed",  # vector hits exist only for processed reports
                },
            })
            if len(formatted) >= max_results:
                break
        return formatted

    def _vector_search(self, params: Dict) -> Dict:
        """Semantic search over the ChromaDB document_chunks collection."""
        query = (params.get("query") or "").strip()
        if not query:
            return {"error": "query is required"}

        company_name = params.get("company_name")
        document_type = params.get("document_type")
        # A list of codes searched inside the index itself (Socrates'
        # presentations), and codes left out of it (the technical leg, which
        # leaves the decks to their own leg). The single document_type stays
        # a filter after the search, as it was.
        document_types = list(params.get("document_types") or ())
        search_kwargs = {}
        if document_types:
            search_kwargs["include_document_types"] = document_types
        if params.get("exclude_document_types"):
            search_kwargs["exclude_document_types"] = tuple(params["exclude_document_types"])
        date_from = self._parse_date(params.get("date_from"), "date_from")
        date_to = self._parse_date(params.get("date_to"), "date_to")
        max_results = max(1, min(int(params.get("max_results", 5)), 20))

        # Over-fetch so post-filtering (type / date / access control) still
        # leaves enough. search_documents already fetches 4x internally, so
        # this multiplier compounds straight into the MMR and cross-encoder
        # candidate counts: a blanket ×4 here made one tool call cost ~30s
        # warm (measured 2026-09-04). Start cheap (×2, or ×4 when a type/date
        # filter guarantees drops); if the post-filters leave the result set
        # underfilled AND the pipeline returned a full page (i.e. widening
        # could actually surface more), retry once with heavier headroom.
        has_post_filter = bool(document_type or date_from or date_to)
        multipliers = [4, 8] if has_post_filter else [2, 6]
        if document_types and not has_post_filter:
            # Filtered inside the index: one pass. A company's decks are a
            # few dozen chunks, so a short page means the threshold cut it,
            # and the widened pass only reranked three times the candidates
            # for weaker passages: 8 s of a deck search's 11 (2026-11-30).
            multipliers = [3]

        from .retrieval_enhancements import apply_relevance_threshold

        formatted: List[Dict] = []
        below_threshold = False
        for multiplier in multipliers:
            fetch_n = max_results * multiplier
            # Unthresholded, so the exhaustion test below counts what the
            # pipeline returned rather than what survived the relevance
            # threshold: a threshold-shortened page read as "corpus
            # exhausted" and stopped filtered searches before the widen.
            candidates = self.rag_manager.search_documents(
                query=query,
                n_results=fetch_n,
                filter_company=company_name,
                threshold=False,
                **search_kwargs,
            )

            if not candidates:
                return {
                    "found": False,
                    "query": query,
                    "message": (f"No document content found for: {query}" if document_types
                                else f"No NI 43-101 report content found for: {query}"),
                    "results": [],
                }

            raw_results = apply_relevance_threshold(candidates)
            below_threshold = all(r.get("below_threshold") for r in raw_results)
            formatted = self._format_visible_results(
                raw_results, max_results, document_types or document_type, date_from, date_to
            )
            if len(formatted) >= max_results or len(candidates) < fetch_n:
                # Filled, or the corpus is exhausted — widening can't help.
                break

        if formatted and below_threshold:
            # The threshold's marked top hit: the closest passage, not a match.
            for row in formatted:
                row["below_threshold"] = True
            return {
                "found": False,
                "below_threshold": True,
                "query": query,
                "message": (
                    "No report passage is relevant enough to answer this. The "
                    "closest one is included for reference only."
                ),
                "total_results": len(formatted),
                "results": formatted,
            }

        return {
            "found": bool(formatted),
            "query": query,
            "filters_applied": {
                "company_name": company_name,
                "document_type": document_type,
                "date_from": date_from.isoformat() if date_from else None,
                "date_to": date_to.isoformat() if date_to else None,
            },
            "total_results": len(formatted),
            "results": formatted,
            "hint": (
                "Pass any source.document_id to reports_get_content to retrieve "
                "the full report."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 2: PostgreSQL structured report search
    # ------------------------------------------------------------------ #

    def _search_technical(self, params: Dict) -> Dict:
        """Structured Django-ORM search over the documents table."""
        company_name = params.get("company_name")
        project_name = params.get("project_name")
        commodity = params.get("commodity")
        document_type = params.get("document_type")
        date_from = self._parse_date(params.get("date_from"), "date_from")
        date_to = self._parse_date(params.get("date_to"), "date_to")
        exact_match = bool(params.get("exact_match", False))
        limit = max(1, min(int(params.get("limit", 20)), 100))

        qs = self._visible_documents().select_related("company", "project")

        # Report type: explicit type, an internal caller's list of types
        # (Socrates' presentations), else the technical-report set.
        if document_type:
            qs = qs.filter(document_type=document_type)
        elif params.get("document_types"):
            qs = qs.filter(document_type__in=list(params["document_types"]))
        else:
            qs = qs.filter(document_type__in=TECHNICAL_REPORT_TYPES)

        # Company / project name matching (exact or partial, parameterized ORM).
        # An internal caller that has already resolved the company passes its
        # id: a name substring pulled in every issuer whose name contains it
        # (the dossier's and documents_list's report lists, found 2026-11-07).
        if params.get("company_id"):
            qs = qs.filter(company_id=int(params["company_id"]))
        elif company_name:
            lookup = "company__name__iexact" if exact_match else "company__name__icontains"
            qs = qs.filter(**{lookup: company_name.strip()})
        if project_name:
            lookup = "project__name__iexact" if exact_match else "project__name__icontains"
            qs = qs.filter(**{lookup: project_name.strip()})

        if commodity:
            qs = qs.filter(project__primary_commodity__iexact=commodity.strip())

        if date_from:
            qs = qs.filter(document_date__gte=date_from)
        if date_to:
            qs = qs.filter(document_date__lte=date_to)

        total = qs.count()
        documents = qs.order_by("-document_date")[:limit]

        # Which of these documents have been processed into the vector store?
        doc_ids = [d.id for d in documents]
        processed_ids = set(
            DocumentChunk.objects.filter(document_id__in=doc_ids)
            .values_list("document_id", flat=True)
            .distinct()
        )

        results: List[Dict] = []
        for doc in documents:
            summary = self._document_summary(doc)
            summary["report_status"] = (
                "processed" if doc.id in processed_ids else "not_processed"
            )
            results.append(summary)

        if not results:
            return {
                "found": False,
                "message": "No technical reports matched the given criteria.",
                "filters_applied": {
                    "company_name": company_name,
                    "project_name": project_name,
                    "commodity": commodity,
                    "document_type": document_type or TECHNICAL_REPORT_TYPES,
                    "date_from": date_from.isoformat() if date_from else None,
                    "date_to": date_to.isoformat() if date_to else None,
                    "exact_match": exact_match,
                },
                "results": [],
            }

        return {
            "found": True,
            "total_matches": total,
            "returned": len(results),
            "results": results,
            "hint": (
                "Pass a document_id to reports_get_content to retrieve the "
                "report's content or URL. 'report_status' shows whether the "
                "report's text is already searchable in the vector database."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 3: Document content retrieval
    # ------------------------------------------------------------------ #

    def _get_content(self, params: Dict) -> Dict:
        """Fetch report content (or an accessible URL) for a given document_id."""
        document_id = params.get("document_id")
        if document_id is None:
            return {"error": "document_id is required"}
        try:
            document_id = int(document_id)
        except (TypeError, ValueError):
            return {"error": f"document_id must be an integer, got '{document_id}'"}

        include_full_text = bool(params.get("include_full_text", True))
        max_chars = max(1_000, min(int(params.get("max_chars", DEFAULT_MAX_CONTENT_CHARS)),
                                   200_000))

        # Look up the document, distinguishing "missing" from "no access".
        doc = (
            Document.objects.select_related("company", "project")
            .filter(id=document_id)
            .first()
        )
        if doc is None:
            return {
                "found": False,
                "error": f"No document found with document_id={document_id}.",
            }
        if not doc.is_public and not self._is_staff:
            return {
                "found": False,
                "error": (
                    f"Document {document_id} is not publicly accessible and the "
                    "current user lacks permission to view it."
                ),
            }

        metadata = self._document_summary(doc)

        # Pull processed chunks (ordered) to reconstruct the report text.
        chunks = list(
            DocumentChunk.objects.filter(document=doc)
            .order_by("chunk_index")
            .values_list("text", flat=True)
        )

        if include_full_text and chunks:
            full_text = "\n".join(chunks)
            truncated = len(full_text) > max_chars
            return {
                "found": True,
                "content_type": "full_text",
                "metadata": metadata,
                "report_status": "processed",
                "chunk_count": len(chunks),
                # Delimited as quoted source material; the chat client's
                # result filter leaves `content` whole (data_filter exempt keys).
                "content": source_block(full_text[:max_chars], url=doc.file_url or None, title=doc.title),
                "truncated": truncated,
                "char_count": min(len(full_text), max_chars),
                "note": (
                    "Reconstructed from overlapping RAG chunks; minor text "
                    "overlap between sections is expected."
                    + (
                        " Output truncated -- increase max_chars to retrieve more."
                        if truncated else ""
                    )
                ),
            }

        # Not processed (or caller only wants the URL): return an accessible URL.
        if not doc.file_url:
            return {
                "found": True,
                "content_type": "unavailable",
                "metadata": metadata,
                "report_status": "not_processed",
                "error": (
                    "This report has not been processed into the vector "
                    "database and has no stored file URL, so its content "
                    "cannot be retrieved."
                ),
            }

        return {
            "found": True,
            "content_type": "url",
            "metadata": metadata,
            "report_status": "processed" if chunks else "not_processed",
            "file_url": doc.file_url,
            "file_format": metadata["file_format"],
            "note": (
                "Full text was not returned"
                + (" (include_full_text=false)." if not include_full_text
                   else " because this report has not been processed yet.")
                # This used to tell the model to run document_process_ni43101_hybrid,
                # which downloaded the PDF and ran Docling inside the gunicorn
                # worker. Reports are processed on the GPU pipeline only, and
                # chat cannot start that.
                + " Give the user this URL to read the report. Processing runs "
                "on the platform's GPU pipeline and cannot be started from chat."
            ),
        }

    # ------------------------------------------------------------------ #
    # Financial filings: annual reports, financial statements, MD&A
    # (core/tasks_financials.py catalogues and indexes these; the chunks
    # carry doc_kind / fiscal_year / fiscal_quarter / period_end /
    # section_type metadata, which is what lets a search be scoped to one
    # statement of one period).
    # ------------------------------------------------------------------ #

    SECTION_GROUPS = {
        "statements": ["balance_sheet", "income_statement", "cash_flow", "equity_changes"],
        "mda": ["mda_overview", "mda_highlights", "mda_exploration", "mda_results",
                "mda_liquidity", "mda_related_party", "mda_share_data", "mda_risks",
                "mda_outlook", "mda_other"],
        "notes": ["notes"],
    }
    FINANCIAL_KINDS = ["annual_fs", "interim_fs", "annual_mda", "interim_mda",
                       "annual_report", "aif", "other_financial"]

    def _financial_tool_definitions(self) -> List[Dict]:
        section_names = sorted({s for group in self.SECTION_GROUPS.values() for s in group}
                               | {"auditor_report", "front_matter"})
        return [
            {
                "name": "reports_financials_list",
                "description": (
                    "List a company's financial filings -- annual audited financial "
                    "statements, quarterly (interim) statements, MD&A and annual reports "
                    "-- by fiscal period, with whether each one's text is searchable. Use "
                    "this to answer 'what financials do we have for X', 'latest quarter', "
                    "or to find a document_id for reports_get_content. Filings are "
                    "collected from company websites nightly."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {"type": "string",
                                         "description": "Company name (partial, case-insensitive). "
                                                        "Optional inside a company chat."},
                        "doc_kind": {"type": "string", "enum": self.FINANCIAL_KINDS,
                                     "description": "Optional. annual_fs, interim_fs, annual_mda, "
                                                    "interim_mda, annual_report, aif."},
                        "fiscal_year": {"type": "integer", "description": "Optional fiscal year."},
                        "fiscal_quarter": {"type": "integer",
                                           "description": "Optional. 1-3 for interims, 4 for the annual filing."},
                        "period_from": {"type": "string", "description": "Optional. Earliest period end, YYYY-MM-DD."},
                        "period_to": {"type": "string", "description": "Optional. Latest period end, YYYY-MM-DD."},
                        "processed_only": {"type": "boolean", "default": False,
                                           "description": "Only filings whose text is searchable."},
                        "limit": {"type": "integer", "default": 20, "description": "Max rows (max 100)."},
                    },
                    "required": [],
                },
            },
            {
                "name": "reports_financials_search",
                "description": (
                    "Semantic search inside processed financial statements and MD&A, "
                    "scoped to a company, a fiscal period and/or one section: "
                    "balance_sheet, income_statement, cash_flow, equity_changes, notes, "
                    "mda_liquidity, mda_results, mda_related_party, mda_share_data, "
                    "mda_risks, mda_outlook, ... (or the groups 'statements', 'mda', "
                    "'notes'). Use for cash position, working capital, going concern, "
                    "net loss, exploration spend, related-party fees, share counts. "
                    "Returns the matching passages with their period and section; "
                    "numbers come back as the filing's own tables."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "What to look for."},
                        "company_name": {"type": "string", "description": "Optional company filter."},
                        "section_type": {"type": "string",
                                         "description": "Optional. One of: " + ", ".join(section_names)
                                                        + ", or a group: statements, mda, notes."},
                        "doc_kind": {"type": "string", "enum": self.FINANCIAL_KINDS,
                                     "description": "Optional filing kind."},
                        "fiscal_year": {"type": "integer", "description": "Optional fiscal year."},
                        "fiscal_quarter": {"type": "integer", "description": "Optional. 1-3, or 4 for annual."},
                        "period_from": {"type": "string", "description": "Optional. Earliest period end, YYYY-MM-DD."},
                        "period_to": {"type": "string", "description": "Optional. Latest period end, YYYY-MM-DD."},
                        "max_results": {"type": "integer", "default": 6, "description": "Max passages (max 20)."},
                    },
                    "required": ["query"],
                },
            },
        ]

    def _resolve_company(self, company_name: Optional[str]):
        """(company, candidates) for a typed name, or the chat's own company;
        (None, names to offer) if unknown. Through `rag_utils.resolve_company`
        since 2026-12-07, as every other Socrates tool: its own iexact and
        unique-icontains match missed a ticker ("LAM.TO"), a former name and
        a spelling the owner settled on the Gaps tab."""
        from core.models import Company
        if company_name and company_name.strip():
            from mcp_servers.rag_utils import resolve_company
            return resolve_company(company_name.strip())
        if self.company_id:
            return Company.objects.filter(id=self.company_id).first(), []
        return None, []

    @staticmethod
    def _no_company(company_name: str, candidates: List[str]) -> Dict:
        return {"found": False,
                "error": f"No company matched '{company_name}'."
                + (" Did you mean: " + "; ".join(candidates) + "?" if candidates else ""),
                "candidates": candidates, "results": []}

    def _financial_row(self, fd, visible_doc_ids) -> Dict:
        processed = fd.document_id in visible_doc_ids
        return {
            "financial_document_id": fd.id,
            "document_id": fd.document_id if processed else None,
            "company": fd.company.name,
            "company_id": fd.company_id,
            "doc_kind": fd.doc_kind,
            "doc_kind_label": fd.get_doc_kind_display(),
            "period": fd.period_label,
            "fiscal_year": fd.fiscal_year,
            "fiscal_quarter": fd.fiscal_quarter,
            "period_end": fd.period_end.isoformat() if fd.period_end else None,
            "includes_mda": fd.includes_mda,
            "title": fd.display_title(),
            "status": "processed" if processed else fd.status,
            "sections_indexed": fd.sections_indexed if processed else [],
            "needs_review": fd.needs_review,
            "source_url": fd.source_url,
        }

    def _financials_list(self, params: Dict) -> Dict:
        from core.models import FinancialDocument

        company, candidates = self._resolve_company(params.get("company_name"))
        if params.get("company_name") and company is None:
            return self._no_company(params.get("company_name"), candidates)
        period_from = self._parse_date(params.get("period_from"), "period_from")
        period_to = self._parse_date(params.get("period_to"), "period_to")
        limit = max(1, min(int(params.get("limit", 20)), 100))

        qs = FinancialDocument.objects.exclude(status="rejected").select_related("company")
        if company is not None:
            qs = qs.filter(company=company)
        if params.get("doc_kind"):
            qs = qs.filter(doc_kind=params["doc_kind"])
        if params.get("fiscal_year"):
            qs = qs.filter(fiscal_year=int(params["fiscal_year"]))
        if params.get("fiscal_quarter"):
            qs = qs.filter(fiscal_quarter=int(params["fiscal_quarter"]))
        if period_from:
            qs = qs.filter(period_end__gte=period_from)
        if period_to:
            qs = qs.filter(period_end__lte=period_to)
        if params.get("processed_only"):
            qs = qs.filter(status="processed")
        total = qs.count()
        rows = list(qs.order_by("-period_end", "doc_kind")[:limit])
        visible = set(
            self._visible_documents().filter(id__in=[r.document_id for r in rows if r.document_id])
            .values_list("id", flat=True)
        )
        results = [self._financial_row(fd, visible) for fd in rows]
        return {
            "found": bool(results),
            "company": company.name if company else None,
            "total_matches": total,
            "returned": len(results),
            "results": results,
            "hint": (
                "Rows with a document_id have searchable text: pass it to "
                "reports_get_content for the full filing, or use "
                "reports_financials_search with section_type to read one statement. "
                "Other rows are catalogued but not yet processed; source_url is the PDF."
            ),
        }

    def _financials_search(self, params: Dict) -> Dict:
        from core.models import FinancialDocument

        query = (params.get("query") or "").strip()
        if not query:
            return {"error": "query is required"}
        company, candidates = self._resolve_company(params.get("company_name"))
        if params.get("company_name") and company is None:
            return self._no_company(params.get("company_name"), candidates)
        period_from = self._parse_date(params.get("period_from"), "period_from")
        period_to = self._parse_date(params.get("period_to"), "period_to")
        max_results = max(1, min(int(params.get("max_results", 6)), 20))

        conditions: List[Dict] = []
        if company is not None:
            conditions.append({"company_id": company.id})
        section = (params.get("section_type") or "").strip().lower()
        if section:
            group = self.SECTION_GROUPS.get(section)
            conditions.append({"section_type": {"$in": group}} if group else {"section_type": section})
        if params.get("doc_kind"):
            conditions.append({"doc_kind": params["doc_kind"]})
        else:
            conditions.append({"doc_kind": {"$in": self.FINANCIAL_KINDS}})
        if params.get("fiscal_year"):
            conditions.append({"fiscal_year": int(params["fiscal_year"])})
        if params.get("fiscal_quarter"):
            conditions.append({"fiscal_quarter": int(params["fiscal_quarter"])})
        where = conditions[0] if len(conditions) == 1 else {"$and": conditions}

        fetch_n = max_results * (4 if (period_from or period_to) else 2)
        try:
            raw = self.rag_manager.collection.query(
                query_texts=[query], n_results=fetch_n, where=where,
                include=["documents", "metadatas", "distances"],
            )
        except Exception as e:
            logger.error("reports_financials_search query failed: %s", e, exc_info=True)
            return {"error": f"Vector search failed: {e}"}

        docs = raw.get("documents") or [[]]
        metas = raw.get("metadatas") or [[]]
        dists = raw.get("distances") or [[]]
        hits = list(zip(docs[0], metas[0], dists[0] if dists and dists[0] else [None] * len(docs[0])))
        if not hits:
            return {"found": False, "query": query, "results": [],
                    "message": "No processed financial-statement content matched. "
                               "reports_financials_list shows what is catalogued."}

        doc_ids = {m.get("document_id") for _, m, _ in hits if m.get("document_id")}
        visible = {d.id: d for d in self._visible_documents().filter(id__in=doc_ids).select_related("company")}
        # Only filings the catalogue still stands behind: a row rejected after
        # processing keeps its vectors until the cleanup runs, and the list
        # tool already hides it.
        fins = {f.document_id: f for f in FinancialDocument.objects.filter(
            document_id__in=doc_ids, status='processed')}

        results: List[Dict] = []
        for text, meta, dist in hits:
            doc = visible.get(meta.get("document_id"))
            if doc is None:
                continue
            fd = fins.get(doc.id)
            if fd is None:
                continue
            if fd and fd.period_end:
                if period_from and fd.period_end < period_from:
                    continue
                if period_to and fd.period_end > period_to:
                    continue
            results.append({
                "rank": len(results) + 1,
                "relevance_score": round(1 - dist, 4) if isinstance(dist, (int, float)) else None,
                "text": source_block(text, url=doc.file_url or None, title=doc.title),
                **page_of(meta),
                "section_type": meta.get("section_type"),
                "section_title": meta.get("section_title"),
                "source": {
                    "document_id": doc.id,
                    "financial_document_id": fd.id if fd else None,
                    "company": doc.company.name,
                    "doc_kind": meta.get("doc_kind"),
                    "period": fd.period_label if fd else None,
                    "period_end": meta.get("period_end"),
                    "document_title": doc.title,
                    "chunk_index": meta.get("chunk_index"),
                },
            })

        # Cross-encoder over every visible candidate, then the relevance
        # threshold, as the report search does. Raw vector top-k called any
        # non-empty collection found:true.
        from .retrieval_enhancements import apply_relevance_threshold, rerank_results

        results = apply_relevance_threshold(rerank_results(query, results, top_k=max_results))
        for rank, row in enumerate(results, 1):
            row["rank"] = rank
            if row.get("rerank_score") is not None:
                row["rerank_score"] = round(row["rerank_score"], 3)
        below_threshold = bool(results) and all(r.get("below_threshold") for r in results)

        return {
            "found": bool(results) and not below_threshold,
            **({"below_threshold": True,
                "message": "No statement passage is relevant enough to answer this. "
                           "The closest one is included for reference only."}
               if below_threshold else {}),
            "query": query,
            "filters_applied": {
                "company": company.name if company else None,
                "section_type": section or None,
                "doc_kind": params.get("doc_kind"),
                "fiscal_year": params.get("fiscal_year"),
                "fiscal_quarter": params.get("fiscal_quarter"),
                "period_from": period_from.isoformat() if period_from else None,
                "period_to": period_to.isoformat() if period_to else None,
            },
            "total_results": len(results),
            "results": results,
            "hint": (
                "Tables are the filing's own rows (pipe-separated). For the whole "
                "statement pass source.document_id to reports_get_content; to compare "
                "periods, run again with fiscal_year / fiscal_quarter changed."
            ),
        }
