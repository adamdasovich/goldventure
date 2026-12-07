"""
RAG (Retrieval-Augmented Generation) Utilities
Handles document chunking, embedding, and semantic search using ChromaDB.
Supports both technical documents (NI 43-101) and news content.

Uses Voyage AI for fast embeddings when available, falls back to local model.
"""

import logging
import re
import threading

import tiktoken
from typing import List, Dict
from pathlib import Path
import anthropic
from django.conf import settings
from core.models import Document, DocumentChunk, NewsChunk
from .embeddings import get_embedding_function
from .retrieval_enhancements import (
    rerank_results, bm25_search_postgres, reciprocal_rank_fusion,
    mmr_diversify, apply_relevance_threshold
)

logger = logging.getLogger(__name__)


# Legal-form words that differ between how a name is typed and how it is
# stored: "Outcrop Silver & Gold Corporation" against the stored "... Corp."
# matched no resolver, so the news search ran unfiltered (2026-09 survey).
_LEGAL_FORM_WORDS = frozenset({
    'corp', 'corporation', 'inc', 'incorporated', 'ltd', 'limited', 'co',
    'company', 'plc', 'llc', 'sa', 'ag', 'nl', 'the', 'and',
})


def _name_key(name: str) -> str:
    words = re.findall(r'[a-z0-9]+', (name or '').casefold())
    return ' '.join(w for w in words if w not in _LEGAL_FORM_WORDS)


def resolve_company(name: str, max_candidates: int = 5):
    """(company, candidates) for a typed company name or ticker.

    One rule for the assistant's tools. Six resolvers used to take `.first()`
    of a substring match, each with its own ambiguity rule, and 17 first words
    are shared by 42 companies — "Silver" or "Aston" answered with whichever
    row Postgres returned first. Here an exact name (current or former),
    ticker or legal name wins; then a substring match that is unique; then a
    comparison that ignores legal forms and punctuation. Anything still
    ambiguous returns no company and up to `max_candidates` names to offer.
    """
    from django.db.models import Q
    from core.models import Company

    term = (name or '').strip()
    if not term:
        return None, []
    qs = Company.objects.filter(is_deleted=False)

    exact = Company.find_by_exact_name(term, queryset=qs)
    if exact is not None:
        return exact, []
    for field in ('ticker_symbol', 'legal_name'):
        rows = list(qs.filter(**{f'{field}__iexact': term})[:2])
        if len(rows) == 1:
            return rows[0], []

    # A ticker typed with its exchange suffix ("LAM.TO", "ABC.V"): the same
    # ticker without it, on that suffix's market only ("SXG.AX" is an ASX
    # code, not a Canadian junior with the same letters). And a spelling the
    # owner has settled as a company on file (core/company_requests.py,
    # 2026-12-07): on 2026-12-06 a reader asked for "LAM.TO" and was told
    # Laramide, on file as LAM, was not. Nothing is corrected by spelling
    # alone: the closest name on file to "Aris Mining" is Karus Mining.
    from core.company_requests import bracket_parts, company_for, listing_agrees, one_listed, ticker_listing
    listing = ticker_listing(term)
    if listing:
        company = one_listed(*listing, queryset=qs)
        if company is not None:
            return company, []
    settled = company_for(term)
    if settled is not None:
        return settled, []

    loose = list(
        qs.filter(Company.name_q(term) | Q(legal_name__icontains=term))
        .order_by('name')[:max_candidates + 1]
    )
    if len(loose) == 1:
        return loose[0], []

    key = _name_key(term)
    if key:
        first = key.split()[0]
        pool = qs.filter(
            Q(name__icontains=first) | Q(legal_name__icontains=first)
            | Q(former_names__icontains=first)
        ).order_by('name')[:200]
        same = [
            c for c in pool
            if key in {_name_key(c.name), _name_key(c.legal_name)}
            or key in {_name_key(n) for n in c.former_names_list}
        ]
        if len(same) == 1:
            return same[0], []
        if same:
            loose = same

    # A name with its listing in brackets ("Aston Bay Holdings (BAY)",
    # "Collective Mining (TSXV: CNL)"), once the full term has found nothing
    # by itself (a bracket can be part of a company's own name: "Xyz
    # Resources (Canada)" is "Xyz Resources (Canada) Inc.", not "Xyz
    # Resources Ltd."): the name alone, by every rule above; then the ticker
    # inside, on the market the bracket names when it names one, and only
    # when that company's name agrees with the one typed (a listing after
    # another issuer's name is how Karus Mining was filed as Vizsla Copper).
    # The candidates offered are the full term's, or the name's when the
    # full term has none.
    parts = bracket_parts(term)
    if parts:
        company, bracket_candidates = resolve_company(parts.name, max_candidates)
        if company is not None:
            return company, []
        if parts.ticker:
            company = one_listed(parts.ticker, parts.exchanges, queryset=qs)
            if company is not None and listing_agrees(parts.name, company):
                return company, []
        if not loose:
            return None, bracket_candidates
    return None, [c.name for c in loose[:max_candidates]]


# A question about how to read or what a term means, as opposed to a fact
# about a company. "What is a PEA" is one; "what is the grade" is not.
_EDUCATIONAL_CUE = re.compile(
    r"\b(?:how (?:do|does|should|to|can)|explain|what (?:is|are) (?:a|an)\b|"
    r"what does .+ mean|meaning of|defin(?:e|ition)|difference between|glossary)",
    re.IGNORECASE,
)


class RAGManager:
    """Manages document chunking, embeddings, and semantic search"""

    def __init__(self):
        """Initialize ChromaDB client and embedding model"""
        # Talk to the chromadb.service HTTP server rather than opening the
        # on-disk store directly.
        #
        # Both were happening at once: `chroma run --path ./chroma_db` serves
        # the GPU worker over :8002, while every Django and Celery process also
        # held a PersistentClient on the same directory. Chroma's persistent
        # client assumes exclusive access to its SQLite file and HNSW segments,
        # so two independent writers can interleave — which is the most likely
        # explanation for the news_chunks segment that later aborted the
        # process with SIGSEGV on any read.
        #
        # Routing through the server leaves exactly one process with file
        # handles. Embeddings are still computed client-side by the embedding
        # function, so retrieval behaviour is unchanged.
        #
        # The client is the process's shared one: workers build a RAGManager
        # per document, reconcile run and finalize pass, and chromadb keeps
        # every HttpClient's System for the life of the process (see
        # core/chroma_client.py).
        from core.chroma_client import chroma_client

        self.chroma_client = chroma_client()
        # Fail here rather than at first query, so a stopped chromadb.service is
        # an obvious startup error instead of a confusing retrieval failure.
        self.chroma_client.heartbeat()

        # Get embedding function (Voyage AI if available, else ChromaDB default)
        self.embedding_function = get_embedding_function()

        # Get or create collection for document chunks (technical reports)
        self.collection = self.chroma_client.get_or_create_collection(
            name="document_chunks",
            metadata={"hnsw:space": "cosine"},  # Cosine similarity for semantic search
            embedding_function=self.embedding_function
        )

        # Get or create collection for news chunks
        self.news_collection = self.chroma_client.get_or_create_collection(
            name="news_chunks",
            metadata={"hnsw:space": "cosine"},
            embedding_function=self.embedding_function
        )

        # Educational guides (/guides/* pages), written by `manage.py
        # import_guides`. Kept apart from document_chunks so a guide passage
        # can never be mistaken for a company's technical report.
        self.guide_collection = self.chroma_client.get_or_create_collection(
            name="guide_chunks",
            metadata={"hnsw:space": "cosine"},
            embedding_function=self.embedding_function
        )

        # Initialize tokenizer for Claude's model
        self.tokenizer = tiktoken.get_encoding("cl100k_base")

        # Initialize Anthropic client for LLM calls
        self.claude_client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)

    def chunk_text(self, text: str, max_tokens: int = 512, overlap_tokens: int = 50) -> List[Dict]:
        """
        Split text into overlapping chunks based on token count

        Args:
            text: The full document text to chunk
            max_tokens: Maximum tokens per chunk
            overlap_tokens: Number of overlapping tokens between chunks

        Returns:
            List of chunks with metadata
        """
        # Tokenize the full text
        tokens = self.tokenizer.encode(text)

        chunks = []
        start_idx = 0

        while start_idx < len(tokens):
            # Get chunk tokens
            end_idx = min(start_idx + max_tokens, len(tokens))
            chunk_tokens = tokens[start_idx:end_idx]

            # Decode back to text
            chunk_text = self.tokenizer.decode(chunk_tokens)

            chunks.append({
                'text': chunk_text,
                'token_count': len(chunk_tokens),
                'start_token': start_idx,
                'end_token': end_idx
            })

            # Move start index forward (with overlap)
            start_idx = end_idx - overlap_tokens

            # Prevent infinite loop on last chunk
            if end_idx >= len(tokens):
                break

        return chunks

    def get_embeddings(self, texts: List[str]) -> List[List[float]]:
        """
        Get embeddings for a list of texts using Claude's embedding model

        Note: Anthropic doesn't provide embeddings directly, so we'll use
        a simple approach: call Claude to generate semantic representations
        For production, you'd use a dedicated embedding model like Voyage AI or OpenAI

        For now, I'll use a workaround with ChromaDB's default embedding function
        """
        # ChromaDB can use its default embedding function (all-MiniLM-L6-v2)
        # This is a lightweight model that works well for semantic search
        return None  # Let ChromaDB handle embeddings automatically

    def store_document_chunks(self, document: Document, text: str) -> int:
        """
        Chunk a document, generate embeddings, and store in both PostgreSQL and ChromaDB

        Args:
            document: Django Document instance
            text: Full document text extracted by Docling

        Returns:
            Number of chunks created
        """
        # Delete existing chunks for this document
        DocumentChunk.objects.filter(document=document).delete()

        # Also remove from ChromaDB — by metadata filter, not a fixed id list:
        # a 300+ page report can exceed 1000 chunks, and the old range(1000)
        # left the tail of the previous run mixed in with the new text
        try:
            self.collection.delete(where={"document_id": document.id})
        except Exception:
            pass  # Ignore if nothing matches in ChromaDB

        # Create chunks
        chunks = self.chunk_text(text)

        # Prepare data for ChromaDB batch insert
        chroma_ids = []
        chroma_texts = []
        chroma_metadatas = []

        # Create DocumentChunk records and prepare ChromaDB data
        for idx, chunk_data in enumerate(chunks):
            chroma_id = f"doc_{document.id}_chunk_{idx}"

            # Save to PostgreSQL
            DocumentChunk.objects.create(
                document=document,
                chunk_index=idx,
                text=chunk_data['text'],
                token_count=chunk_data['token_count'],
                chroma_id=chroma_id
            )

            # Prepare for ChromaDB
            chroma_ids.append(chroma_id)
            chroma_texts.append(chunk_data['text'])
            chroma_metadatas.append({
                'document_id': document.id,
                'chunk_index': idx,
                'company': document.company.name,
                # company_id is what filtered retrieval matches on — the name
                # string varies with how a caller types it. Every other writer
                # (reindex, reconcile) already includes it; omitting it here
                # would make this writer's chunks invisible to company-scoped
                # search.
                'company_id': document.company_id,
                'document_type': document.document_type,
                'document_date': str(document.document_date),
                'document_title': document.title[:100]  # Truncate for metadata
            })

        # Batch insert into ChromaDB (it will auto-generate embeddings).
        #
        # This write is not in the same transaction as the DocumentChunk rows
        # above, which are already committed with their chroma_ids. If it fails
        # silently, Postgres claims those chunks are indexed when they are not —
        # that is how the index drifted to ~10% coverage. Failing loudly here
        # lets the caller retry; `manage.py reindex_chroma` repairs the backlog.
        if chroma_ids:
            try:
                self.collection.add(
                    ids=chroma_ids,
                    documents=chroma_texts,
                    metadatas=chroma_metadatas
                )
            except Exception:
                logger.exception(
                    "ChromaDB add failed for document %s (%d chunks). "
                    "Postgres rows are committed but unindexed — "
                    "run `manage.py reindex_chroma` to repair.",
                    document.id, len(chroma_ids),
                )
                raise

        return len(chunks)

    def _hydrate_bm25_metadata(self, bm25_results: List[Dict]) -> None:
        """
        Fill in document metadata for BM25 chunk hits, in place.

        Mirrors the metadata written to ChromaDB in `store_document_chunks`, so
        a caller cannot tell which retrieval leg a result came from.
        """
        if not bm25_results:
            return

        chunk_ids = [r.get('id') for r in bm25_results if r.get('id')]
        rows = (
            DocumentChunk.objects
            .filter(id__in=chunk_ids)
            .select_related('document', 'document__company')
        )
        by_id = {c.id: c for c in rows}

        for result in bm25_results:
            chunk = by_id.get(result.get('id'))
            if not chunk:
                # Fall back to the old stub rather than dropping the result.
                result.setdefault('metadata', {
                    'document_id': result.get('id', ''),
                    'chunk_index': result.get('chunk_index', 0),
                })
                continue

            doc = chunk.document
            meta = {
                'document_id': doc.id,
                'chunk_index': chunk.chunk_index,
                'company': doc.company.name,
                'company_id': doc.company_id,
                'document_type': doc.document_type,
                'document_date': str(doc.document_date),
                'document_title': (doc.title or '')[:100],
            }
            if chunk.page_number is not None:
                meta['page_number'] = chunk.page_number
            if chunk.section_title:
                meta['section_title'] = chunk.section_title

            result['metadata'] = meta
            result['document_id'] = doc.id
            result['chunk_index'] = chunk.chunk_index

    def _hydrate_bm25_news_metadata(self, bm25_results: List[Dict]) -> None:
        """Fill in news metadata for BM25 chunk hits, in place."""
        if not bm25_results:
            return

        chunk_ids = [r.get('id') for r in bm25_results if r.get('id')]
        rows = (
            NewsChunk.objects
            .filter(id__in=chunk_ids)
            .select_related('company')
        )
        by_id = {c.id: c for c in rows}

        for result in bm25_results:
            result['source_type'] = 'news'
            chunk = by_id.get(result.get('id'))
            if not chunk:
                result.setdefault('metadata', {
                    'source_id': result.get('id', ''),
                    'chunk_index': result.get('chunk_index', 0),
                })
                continue

            company_name = chunk.company.name if chunk.company else ''
            meta = {
                'chunk_index': chunk.chunk_index,
                'company': company_name,
                'company_id': chunk.company_id,
                'content_type': chunk.content_type,
                # source_id mirrors the vector leg's metadata so RRF can
                # deduplicate the SAME chunk found by both legs — without it
                # the two legs never shared a key and duplicates survived
                'source_id': (chunk.news_release_id or chunk.news_article_id),
                'title': (chunk.source_title or '')[:100],
                'url': chunk.source_url or '',
                'date': str(chunk.source_date) if chunk.source_date else '',
            }
            result['metadata'] = meta
            # search_news's vector leg also exposes these at the top level.
            result['title'] = meta['title']
            result['date'] = meta['date']
            result['company'] = company_name

    def _resolve_company_filter(self, filter_company):
        """
        Resolve a human-typed company name to (company_id, canonical_name).

        Chat callers pass whatever the user typed — "Nobel Resources" — while
        chunk metadata and the companies table store "Nobel Resources Corp.".
        Both retrieval legs used to filter by exact string equality, so any
        non-verbatim name returned zero chunks and the assistant concluded the
        documents did not exist: measured 2026-09-05 with the Cuprita 43-101,
        the morning after it was ingested, when "give me the highlights of
        Nobel Resources latest 43-101" came back "no report has been filed".

        Every chunk's metadata carries company_id, so resolve the name once
        (resolve_company, the shared rule) and filter on the id. Ambiguous or
        unknown names fall back to the old literal behaviour — no worse than
        before.
        """
        if not filter_company:
            return None, None
        company, _ = resolve_company(filter_company)
        if company:
            return company.id, company.name
        return None, filter_company.strip()

    # Document types the default document search leaves out. Information
    # circulars (core/tasks_circulars.py) share the document_chunks
    # collection with the technical reports and financial filings; without
    # this, every caller of search_documents -- Socrates' technical search,
    # the document search server, the due-diligence tool -- would have
    # returned compensation tables and proxy instructions as report
    # passages. A circular search passes exclude_document_types=() and its
    # own filter.
    DEFAULT_EXCLUDED_DOCUMENT_TYPES = ('info_circular',)

    def search_documents(self, query: str, n_results: int = 5, filter_company: str = None,
                         threshold: bool = True,
                         exclude_document_types=DEFAULT_EXCLUDED_DOCUMENT_TYPES,
                         include_document_types=None) -> List[Dict]:
        """
        Hybrid search across document chunks: vector (ChromaDB) + BM25 (PostgreSQL),
        merged via Reciprocal Rank Fusion, then re-ranked with a cross-encoder.

        Pipeline: ChromaDB top-4x + BM25 top-4x → RRF merge → cross-encoder → top-k

        Args:
            query: User's question or search query
            n_results: Number of results to return
            filter_company: Optional company name to filter results
            threshold: Apply the relevance threshold. A caller that needs the
                pre-threshold count (reports_vector_search's widen test)
                passes False and applies it itself.
            exclude_document_types: document_type values left out of both
                legs (DEFAULT_EXCLUDED_DOCUMENT_TYPES: the circulars).
            include_document_types: when given, both legs keep only these
                document_type values (Socrates' presentation search: a deck
                is about 20 chunks beside a company's hundreds of report
                chunks, so a filter after the search found none of it).

        Returns:
            List of relevant chunks with metadata and scores
        """
        # Filter on company_id, resolved from whatever name the caller typed.
        # See _resolve_company_filter for why exact-name matching failed.
        company_id, canonical_name = self._resolve_company_filter(filter_company)
        conditions = []
        if company_id:
            conditions.append({"company_id": company_id})
        elif canonical_name:
            conditions.append({"company": canonical_name})
        excluded = list(exclude_document_types or ())
        if len(excluded) == 1:
            conditions.append({"document_type": {"$ne": excluded[0]}})
        elif excluded:
            conditions.append({"document_type": {"$nin": excluded}})
        included = [t for t in (include_document_types or ()) if t not in excluded]
        if len(included) == 1:
            conditions.append({"document_type": included[0]})
        elif included:
            conditions.append({"document_type": {"$in": included}})
        where_filter = None
        if len(conditions) == 1:
            where_filter = conditions[0]
        elif conditions:
            where_filter = {"$and": conditions}

        # Over-fetch 4x candidates from each source for merging + re-ranking
        fetch_count = n_results * 4

        # --- Vector search (ChromaDB) ---
        results = self.collection.query(
            query_texts=[query],
            n_results=fetch_count,
            where=where_filter
        )

        vector_results = []
        if results and results['documents']:
            for idx in range(len(results['documents'][0])):
                vector_results.append({
                    'text': results['documents'][0][idx],
                    'metadata': results['metadatas'][0][idx],
                    'distance': results['distances'][0][idx] if results.get('distances') else None,
                    'document_id': results['metadatas'][0][idx]['document_id'],
                    'chunk_index': results['metadatas'][0][idx]['chunk_index']
                })

        # --- BM25 keyword search (PostgreSQL) ---
        bm25_results = bm25_search_postgres(
            query, DocumentChunk, top_k=fetch_count,
            filter_company=canonical_name, filter_company_id=company_id,
            exclude_document_types=excluded,
            include_document_types=included,
        )
        # Normalize BM25 results to match vector result format.
        #
        # bm25_search_postgres returns raw chunk rows (id/text/chunk_index) with
        # no document context. Stubbing metadata here left every BM25-sourced
        # passage with no company or document title, so citations rendered blank
        # whenever a hit came from the keyword leg rather than the vector leg.
        # Hydrate from Postgres in one query so both legs carry the same shape.
        self._hydrate_bm25_metadata(bm25_results)

        # --- Reciprocal Rank Fusion ---
        merged = reciprocal_rank_fusion(vector_results, bm25_results)

        # --- MMR diversity (select 2x top_k diverse candidates for re-ranking) ---
        diverse = mmr_diversify(merged, top_k=n_results * 2, lambda_param=0.7)

        # --- Cross-encoder re-ranking on diverse set ---
        formatted_results = rerank_results(query, diverse, top_k=n_results)

        # --- Relevance threshold (filter out clearly irrelevant results) ---
        if threshold:
            formatted_results = apply_relevance_threshold(formatted_results)

        return formatted_results

    def get_context_for_query(self, query: str, company: str = None, max_chunks: int = 5) -> str:
        """
        Get relevant context from documents to answer a query

        Args:
            query: User's question
            company: Optional company name to filter results
            max_chunks: Maximum number of chunks to include

        Returns:
            Formatted context string to include in Claude prompt
        """
        results = self.search_documents(query, n_results=max_chunks, filter_company=company)
        # The threshold keeps its top hit, marked, when nothing clears the
        # bar. Handed over as a "Source" the model cited it as the answer;
        # leaving it out lets "not in the reports" be said.
        results = [r for r in results if not r.get('below_threshold')]

        # Educational guides ride along with document-context calls, so a
        # "how do I read the resource table" question answered through the
        # report tools still gets the explanatory material. Labelled "Guide"
        # rather than "Source" so the model never cites a guide as a report.
        # Not on a fact question about a named company: the -1.0 cutoff let
        # guides into 2 of 5 such questions (2026-09 survey), as noise.
        guide_results = []
        if not company or not self._resolve_company_filter(company)[0] \
                or _EDUCATIONAL_CUE.search(query or ''):
            guide_results = self._safe_search_guides(query, n_results=min(3, max_chunks))

        if not results and not guide_results:
            return "No relevant document content found."

        # Format context
        context_parts = []
        for idx, result in enumerate(results, 1):
            meta = result['metadata']
            context_parts.append(
                f"[Source {idx}: {meta['document_title']} ({meta['document_date']})]\n"
                f"{result['text']}\n"
            )

        for idx, result in enumerate(guide_results, 1):
            context_parts.append(
                f"[Guide {idx}: {result.get('title', 'Guide')} — {result.get('url', '')}]\n"
                f"{result['text']}\n"
            )

        return "\n---\n".join(context_parts)

    # ------------------------------------------------------------------
    # Educational guides (/guides/* pages)
    # ------------------------------------------------------------------

    def store_guide_chunks(self, guide, text: str) -> int:
        """
        Chunk one guide and (re)write its vectors in the guide_chunks collection.

        Replaces whatever the collection held for this guide first, filtered
        by guide_id, so a shortened guide does not leave stale tail chunks
        behind. Raises on a failed ChromaDB write so the importer can report
        it instead of recording a chunk_count that is not in the index.
        """
        try:
            self.guide_collection.delete(where={"guide_id": guide.id})
        except Exception:
            pass  # nothing indexed yet

        chunks = self.chunk_text(text)
        if not chunks:
            return 0

        ids, texts, metadatas = [], [], []
        for idx, chunk in enumerate(chunks):
            ids.append(f"guide_{guide.id}_chunk_{idx}")
            texts.append(chunk['text'])
            metadatas.append({
                'guide_id': guide.id,
                'slug': guide.slug,
                # guide, methodology, tool, product, faq, policy (Guide.kind)
                'kind': getattr(guide, 'kind', '') or 'guide',
                'title': guide.title[:200],
                'url': guide.url,
                'chunk_index': idx,
            })

        # Voyage accepts 128 texts per call; the largest guide is well under
        # that, but batch anyway so a longer one added later does not fail.
        batch = 100
        for start in range(0, len(ids), batch):
            self.guide_collection.add(
                ids=ids[start:start + batch],
                documents=texts[start:start + batch],
                metadatas=metadatas[start:start + batch],
            )
        return len(chunks)

    def search_guides(self, query: str, n_results: int = 5, slug: str = None) -> List[Dict]:
        """
        Semantic search over the educational guides, cross-encoder re-ranked.

        No BM25 leg: the guides are ~14 pages, so the vector search alone
        recalls well, and GuideServer adds its own keyword fallback against
        Guide.body_text in Postgres for exact-phrase questions.
        """
        where = {"slug": slug} if slug else None
        try:
            raw = self.guide_collection.query(
                query_texts=[query],
                n_results=n_results * 3,
                where=where,
            )
        except Exception:
            logger.exception("guide_chunks query failed")
            return []

        candidates = []
        if raw and raw.get('documents') and raw['documents'][0]:
            for idx in range(len(raw['documents'][0])):
                meta = raw['metadatas'][0][idx]
                candidates.append({
                    'text': raw['documents'][0][idx],
                    'metadata': meta,
                    'distance': raw['distances'][0][idx] if raw.get('distances') else None,
                    'source_type': 'guide',
                    'title': meta.get('title', 'Guide'),
                    'url': meta.get('url', ''),
                    'slug': meta.get('slug', ''),
                })

        if not candidates:
            return []

        ranked = rerank_results(query, candidates, top_k=n_results)
        return apply_relevance_threshold(ranked)

    def _safe_search_guides(self, query: str, n_results: int = 3) -> List[Dict]:
        """
        search_guides for the ride-along on report/news context: never raises,
        and drops borderline hits. apply_relevance_threshold keeps at least one
        result so an explicit guide search is never empty, but a guide passage
        appended to every "what did the 43-101 say about recoveries" answer
        must earn its place — below -1.0 on the cross-encoder it is noise.
        """
        try:
            hits = self.search_guides(query, n_results=n_results)
        except Exception:
            logger.exception("guide search failed; continuing without guides")
            return []
        return [h for h in hits
                if h.get('rerank_score') is None or h['rerank_score'] >= -1.0]

    def search_news(self, query: str, n_results: int = 5, filter_company: str = None) -> List[Dict]:
        """
        Hybrid search across news chunks: vector (ChromaDB) + BM25 (PostgreSQL),
        merged via Reciprocal Rank Fusion, then re-ranked with a cross-encoder.

        Args:
            query: User's question or search query
            n_results: Number of results to return
            filter_company: Optional company name to filter results

        Returns:
            List of relevant news chunks with metadata
        """
        # Filter on company_id, resolved from whatever name the caller typed.
        # See _resolve_company_filter for why exact-name matching failed.
        company_id, canonical_name = self._resolve_company_filter(filter_company)
        where_filter = None
        if company_id:
            where_filter = {"company_id": company_id}
        elif canonical_name:
            where_filter = {"company": canonical_name}

        # Over-fetch 4x candidates from each source
        fetch_count = n_results * 4

        # --- Vector search (ChromaDB) ---
        results = self.news_collection.query(
            query_texts=[query],
            n_results=fetch_count,
            where=where_filter
        )

        vector_results = []
        if results and results['documents'] and results['documents'][0]:
            for idx in range(len(results['documents'][0])):
                meta = results['metadatas'][0][idx]
                vector_results.append({
                    'text': results['documents'][0][idx],
                    'metadata': meta,
                    'distance': results['distances'][0][idx] if results.get('distances') else None,
                    'source_type': 'news',
                    'title': meta.get('title', 'Unknown'),
                    'date': meta.get('date', ''),
                    'company': meta.get('company', '')
                })

        # --- BM25 keyword search (PostgreSQL) ---
        bm25_results = bm25_search_postgres(
            query, NewsChunk, top_k=fetch_count,
            filter_company=canonical_name, filter_company_id=company_id,
        )
        # Same hydration as search_documents: without it, keyword-sourced hits
        # reach the caller with no title, date or company attribution.
        self._hydrate_bm25_news_metadata(bm25_results)

        # --- Reciprocal Rank Fusion ---
        merged = reciprocal_rank_fusion(vector_results, bm25_results)

        # --- MMR diversity (select 2x top_k diverse candidates for re-ranking) ---
        diverse = mmr_diversify(merged, top_k=n_results * 2, lambda_param=0.7)

        # --- Cross-encoder re-ranking on diverse set ---
        formatted_results = rerank_results(query, diverse, top_k=n_results)

        # --- Relevance threshold (filter out clearly irrelevant results) ---
        formatted_results = apply_relevance_threshold(formatted_results)

        return formatted_results

    def search_all(
        self,
        query: str,
        n_results: int = 5,
        filter_company: str = None,
        include_documents: bool = True,
        include_news: bool = True,
        include_guides: bool = True,
    ) -> Dict[str, List[Dict]]:
        """
        Search across technical documents, news content and educational guides

        Args:
            query: User's question
            n_results: Number of results per source type
            filter_company: Optional company name filter
            include_documents: Whether to search technical documents
            include_news: Whether to search news content
            include_guides: Whether to search the educational guides

        Returns:
            Dictionary with 'documents', 'news' and 'guides' result lists
        """
        results = {
            'documents': [],
            'news': [],
            'guides': [],
            'combined': []
        }

        if include_documents:
            results['documents'] = self.search_documents(
                query, n_results=n_results, filter_company=filter_company
            )

        if include_news:
            results['news'] = self.search_news(
                query, n_results=n_results, filter_company=filter_company
            )

        # Guides are not company-scoped; a company filter narrows the reports
        # and news, not the explanatory material.
        if include_guides:
            results['guides'] = self._safe_search_guides(query, n_results=n_results)

        # Combine and sort by relevance. Results have been through RRF and
        # (when available) cross-encoder reranking — those scores ARE the
        # final ordering. The old distance-based score defaulted BM25 hits
        # (distance=None) to 0.5 and scored perfect matches (distance 0.0,
        # falsy) 0.5 too, making the interleaved ordering near-arbitrary.
        def _relevance(item):
            if item.get('rerank_score') is not None:
                return item['rerank_score']
            if item.get('rrf_score') is not None:
                return item['rrf_score']
            if item.get('distance') is not None:
                return 1 - item['distance']
            return 0.5

        combined = []

        for doc in results['documents']:
            combined.append({
                **doc,
                'source_type': 'document',
                'relevance': _relevance(doc)
            })

        for news in results['news']:
            combined.append({
                **news,
                'source_type': 'news',
                'relevance': _relevance(news)
            })

        for guide in results['guides']:
            combined.append({
                **guide,
                'source_type': 'guide',
                'relevance': _relevance(guide)
            })

        # Sort by relevance (highest first)
        combined.sort(key=lambda x: x['relevance'], reverse=True)
        results['combined'] = combined[:n_results * 2]  # Return up to 2x n_results

        return results

    def get_combined_context(
        self,
        query: str,
        company: str = None,
        max_chunks: int = 5
    ) -> str:
        """
        Get context from both documents and news for answering questions

        Args:
            query: User's question
            company: Optional company filter
            max_chunks: Max chunks from each source type

        Returns:
            Formatted context string with both document and news sources
        """
        results = self.search_all(
            query=query,
            n_results=max_chunks,
            filter_company=company
        )
        # As in get_context_for_query: a below-threshold top hit is not context.
        for key in ('documents', 'news'):
            results[key] = [r for r in results[key] if not r.get('below_threshold')]

        context_parts = []

        # Add document context
        if results['documents']:
            context_parts.append("=== TECHNICAL DOCUMENTS ===")
            for idx, result in enumerate(results['documents'][:max_chunks], 1):
                meta = result['metadata']
                context_parts.append(
                    f"[Document {idx}: {meta.get('document_title', 'Unknown')} ({meta.get('document_date', '')})]\n"
                    f"{result['text']}"
                )

        # Add news context
        if results['news']:
            context_parts.append("\n=== NEWS & PRESS RELEASES ===")
            for idx, result in enumerate(results['news'][:max_chunks], 1):
                context_parts.append(
                    f"[News {idx}: {result.get('title', 'Unknown')} ({result.get('date', '')})]\n"
                    f"Company: {result.get('company', 'Unknown')}\n"
                    f"{result['text']}"
                )

        # Add guide context
        if results['guides']:
            context_parts.append("\n=== EDUCATIONAL GUIDES (site content, not company filings) ===")
            for idx, result in enumerate(results['guides'][:max_chunks], 1):
                context_parts.append(
                    f"[Guide {idx}: {result.get('title', 'Guide')} — {result.get('url', '')}]\n"
                    f"{result['text']}"
                )

        if not context_parts:
            return "No relevant content found in documents, news or guides."

        return "\n\n---\n\n".join(context_parts)


_shared_rag_manager: RAGManager = None
_shared_rag_manager_lock = threading.Lock()


def get_rag_manager() -> RAGManager:
    """
    Process-wide shared RAGManager.

    Constructing a RAGManager connects to ChromaDB and (via the embedding
    function) pulls in the voyageai → transformers → torch import chain —
    ~25s cold, measured 2026-09-04. Before this existed, every chat request
    built one per tool server (insights and ni43101 EACH built their own in a
    single request), so the cost was paid repeatedly instead of once per
    process. Callers on the chat path must use this instead of RAGManager().
    """
    global _shared_rag_manager
    if _shared_rag_manager is None:
        with _shared_rag_manager_lock:
            if _shared_rag_manager is None:
                _shared_rag_manager = RAGManager()
    return _shared_rag_manager
