"""
RAG Retrieval Enhancements
Provides cross-encoder re-ranking, BM25 hybrid search, MMR diversity,
and semantic relevance thresholding for improved retrieval quality.
"""

import logging
import math
import threading

import numpy as np
from typing import List, Dict

logger = logging.getLogger(__name__)

# Lazy-loaded globals to avoid import-time model loading. The lock matters
# since gunicorn's boot warmup thread (backend/gunicorn.conf.py) can race a
# real request into this function; without it both would load a full torch
# model concurrently.
_cross_encoder = None
_cross_encoder_load_failed = False
_cross_encoder_lock = threading.Lock()


def _get_cross_encoder():
    """Lazy-load cross-encoder model on first use (thread-safe)."""
    global _cross_encoder, _cross_encoder_load_failed
    if _cross_encoder is not None:
        return _cross_encoder
    if _cross_encoder_load_failed:
        return None
    with _cross_encoder_lock:
        if _cross_encoder is not None or _cross_encoder_load_failed:
            return _cross_encoder
        try:
            from sentence_transformers import CrossEncoder
            _cross_encoder = CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')
            logger.info("Cross-encoder model loaded: cross-encoder/ms-marco-MiniLM-L-6-v2")
            return _cross_encoder
        except Exception as e:
            _cross_encoder_load_failed = True
            logger.warning(f"Failed to load cross-encoder model: {e}. Re-ranking disabled.")
            return None


def rerank_results(query: str, results: List[Dict], top_k: int = 5) -> List[Dict]:
    """
    Re-rank search results using a cross-encoder for improved precision.

    The cross-encoder scores each (query, passage) pair jointly, producing
    much more accurate relevance scores than bi-encoder cosine similarity.

    Args:
        query: The search query
        results: List of result dicts, each must have a 'text' key
        top_k: Number of top results to return after re-ranking

    Returns:
        Re-ranked results (top_k), each with an added 'rerank_score' field
    """
    if not results:
        return results

    encoder = _get_cross_encoder()
    if encoder is None:
        return results[:top_k]

    pairs = [(query, r['text']) for r in results]

    try:
        # Serialized under the model lock: with gthread workers two request
        # threads can reach predict() concurrently, and two BERT forward
        # passes competing on a 2-vCPU box are slower than queued ones —
        # plus CrossEncoder.predict isn't documented thread-safe.
        with _cross_encoder_lock:
            scores = encoder.predict(pairs)

        for i, result in enumerate(results):
            result['rerank_score'] = float(scores[i])

        results.sort(key=lambda x: x['rerank_score'], reverse=True)
        return results[:top_k]

    except Exception as e:
        logger.warning(f"Cross-encoder re-ranking failed: {e}. Returning original order.")
        return results[:top_k]


# ---------------------------------------------------------------------------
# Improvement 2: BM25 Hybrid Search with Reciprocal Rank Fusion
# ---------------------------------------------------------------------------

def bm25_score_results(query: str, candidates: List[Dict]) -> List[Dict]:
    """
    Score candidate results using BM25 for keyword relevance.

    Args:
        query: The search query
        candidates: List of result dicts with 'text' key

    Returns:
        Same candidates with 'bm25_score' added, sorted by BM25 score descending
    """
    if not candidates:
        return candidates

    try:
        from rank_bm25 import BM25Okapi
    except ImportError:
        logger.warning("rank_bm25 not installed. BM25 scoring disabled.")
        for c in candidates:
            c['bm25_score'] = 0.0
        return candidates

    # Tokenize corpus and query
    tokenized_corpus = [doc['text'].lower().split() for doc in candidates]
    tokenized_query = query.lower().split()

    try:
        bm25 = BM25Okapi(tokenized_corpus)
        scores = bm25.get_scores(tokenized_query)

        for i, candidate in enumerate(candidates):
            candidate['bm25_score'] = float(scores[i])

        return candidates

    except Exception as e:
        logger.warning(f"BM25 scoring failed: {e}")
        for c in candidates:
            c['bm25_score'] = 0.0
        return candidates


# Words that say nothing about which chunk is wanted. The 'english' text
# search config drops its own stop words too; these are the question words
# and platform nouns a chat query carries on top of them.
_FTS_STOP = frozenset({
    "the", "and", "for", "with", "what", "when", "where", "which", "who", "why",
    "how", "did", "does", "has", "have", "had", "was", "were", "are", "been",
    "about", "from", "into", "that", "this", "these", "those", "their", "they",
    "say", "said", "says", "tell", "show", "find", "give", "news", "release",
    "releases", "announce", "announced", "announcement", "company", "companies",
    "recent", "latest", "any", "all", "its", "our", "your",
})


def _fts_terms(query: str, limit: int = 12) -> List[str]:
    """The query words worth matching: three letters or more, not a stop
    word, in order of appearance, de-duplicated."""
    import re
    seen = []
    for word in re.findall(r"[a-z0-9][a-z0-9\-]+", (query or "").lower()):
        if len(word) >= 3 and word not in _FTS_STOP and word not in seen:
            seen.append(word)
    return seen[:limit]


def fts_query(terms, op: str = '&', config: str = 'english'):
    """One Postgres full-text query over ``terms``: a plain SearchQuery per
    term, combined with ``op`` ('&' / 'and' = every term must match,
    '|' / 'or' = any term). None for no terms.

    The three keyword searches (this module's BM25 candidate filter,
    socrates_tools._news_search, people_tools._releases) build their tsquery
    here, so the text search config or the search_type changes in one place."""
    from django.contrib.postgres.search import SearchQuery
    op = {'and': '&', 'or': '|'}.get(str(op).lower(), op)
    if op not in ('&', '|'):
        raise ValueError(f"fts_query: op must be '&' or '|', not {op!r}")
    tsq = None
    for term in terms:
        part = SearchQuery(term, config=config)
        if tsq is None:
            tsq = part
        else:
            tsq = (tsq & part) if op == '&' else (tsq | part)
    return tsq


def _has_fts_index(model_class) -> bool:
    """Whether the model declares the full-text GIN index the candidate
    filter relies on (NewsChunk.FTS_INDEX_NAME). Without it the filter would
    be a sequential scan of the whole table per term."""
    name = getattr(model_class, "FTS_INDEX_NAME", None)
    if not name:
        return False
    return any(getattr(ix, "name", "") == name for ix in model_class._meta.indexes)


def bm25_search_postgres(query: str, model_class, top_k: int = 20,
                         filter_company: str = None,
                         filter_company_id: int = None,
                         exclude_document_types=(),
                         include_document_types=()) -> List[Dict]:
    """
    BM25 keyword search against PostgreSQL-stored chunks.

    Fetches chunks from the DB, scores them with BM25, returns top-k.
    At typical corpus sizes (hundreds to low thousands of chunks per company),
    this is fast enough without caching.

    Args:
        query: Search query
        model_class: Django model class (DocumentChunk or NewsChunk)
        top_k: Number of results to return
        filter_company: Optional company name filter
        exclude_document_types: Document.document_type values left out
            (DocumentChunk only; ignored for a model with no document)
        include_document_types: when given, only these Document.document_type
            values (DocumentChunk only), e.g. the corporate presentations

    Returns:
        List of result dicts with text, metadata, and bm25_score
    """
    try:
        from rank_bm25 import BM25Okapi
    except ImportError:
        logger.warning("rank_bm25 not installed. BM25 PostgreSQL search disabled.")
        return []

    try:
        # Build queryset
        qs = model_class.objects.all()

        # Prefer the resolved id: exact name equality silently returned zero
        # rows for any name the caller didn't type verbatim ("Nobel Resources"
        # vs the stored "Nobel Resources Corp.").
        if filter_company_id:
            if hasattr(model_class, 'document'):
                qs = qs.filter(document__company_id=filter_company_id)
            elif hasattr(model_class, 'company'):
                qs = qs.filter(company_id=filter_company_id)
        elif filter_company:
            # DocumentChunk: company is on Document, NewsChunk: has direct company FK
            if hasattr(model_class, 'document'):
                qs = qs.filter(document__company__name=filter_company)
            elif hasattr(model_class, 'company'):
                qs = qs.filter(company__name=filter_company)
        if exclude_document_types and hasattr(model_class, 'document'):
            qs = qs.exclude(document__document_type__in=list(exclude_document_types))
        if include_document_types and hasattr(model_class, 'document'):
            qs = qs.filter(document__document_type__in=list(include_document_types))

        # Fetch id and text — limit to 2000 chunks to bound memory
        # Candidates. The newest 2,000 chunks alone are days of news out of
        # 145,000, so a name or a rare term from months back never reached
        # BM25 ("David Harquail", 2026-10-14: the only hit was an unrelated
        # issuer's). Where the model has a full-text index, the candidates
        # are the newest 2,000 chunks containing ANY meaningful query word,
        # found through the index; BM25 then ranks them. A query with no
        # usable word, or one that matches nothing, keeps the old window.
        chunks = []
        terms = _fts_terms(query)
        if terms and _has_fts_index(model_class):
            from django.contrib.postgres.search import SearchVector
            chunks = list(
                qs.annotate(_fts=SearchVector('text', config='english'))
                  .filter(_fts=fts_query(terms, op='|'))
                  .values('id', 'text', 'chunk_index')
                  .order_by('-id')[:2000]
            )
        if not chunks:
            chunks = list(qs.values('id', 'text', 'chunk_index').order_by('-id')[:2000])

        if not chunks:
            return []

        # Build BM25 index
        tokenized_corpus = [c['text'].lower().split() for c in chunks]
        tokenized_query = query.lower().split()

        bm25 = BM25Okapi(tokenized_corpus)
        scores = bm25.get_scores(tokenized_query)

        # Attach scores and sort
        for i, chunk in enumerate(chunks):
            chunk['bm25_score'] = float(scores[i])

        chunks.sort(key=lambda x: x['bm25_score'], reverse=True)
        return chunks[:top_k]

    except Exception as e:
        logger.warning(f"BM25 PostgreSQL search failed: {e}")
        return []


def reciprocal_rank_fusion(
    vector_results: List[Dict],
    bm25_results: List[Dict],
    k: int = 60
) -> List[Dict]:
    """
    Merge vector search and BM25 results using Reciprocal Rank Fusion.

    RRF score = sum(1 / (k + rank)) across all retrieval sources.
    This is robust to score scale differences between retrievers.

    Args:
        vector_results: Results from vector search (ChromaDB), ordered by relevance
        bm25_results: Results from BM25 search, ordered by BM25 score
        k: RRF constant (default 60, standard value from the RRF paper)

    Returns:
        Merged and de-duplicated results sorted by RRF score
    """
    # Score map: unique_key -> {result_dict, rrf_score}
    fused = {}

    def _result_key(result: Dict) -> str:
        """Generate unique key for de-duplication.

        News chunks carry (content_type, source_id); document chunks carry
        document_id. The old document_id-only key collapsed to "_<idx>" for
        every news vector hit, so chunk 0 of twenty different releases
        collided into one key — one survivor, the rest silently dropped.
        """
        meta = result.get('metadata', {})
        chunk_idx = meta.get('chunk_index', result.get('chunk_index', ''))
        if meta.get('source_id') is not None or meta.get('content_type'):
            return f"{meta.get('content_type', '')}_{meta.get('source_id', '')}_{chunk_idx}"
        doc_id = meta.get('document_id', result.get('id', ''))
        return f"{doc_id}_{chunk_idx}"

    # Score vector results by rank
    for rank, result in enumerate(vector_results):
        key = _result_key(result)
        rrf_score = 1.0 / (k + rank + 1)
        if key in fused:
            fused[key]['rrf_score'] += rrf_score
        else:
            fused[key] = {**result, 'rrf_score': rrf_score}

    # Score BM25 results by rank
    for rank, result in enumerate(bm25_results):
        key = _result_key(result)
        rrf_score = 1.0 / (k + rank + 1)
        if key in fused:
            fused[key]['rrf_score'] += rrf_score
        else:
            # BM25-only result — carry the WHOLE dict forward. Rebuilding it
            # field-by-field stripped the top-level title/date/company that
            # _hydrate_bm25_news_metadata just attached, so keyword-only news
            # hits rendered as "[News: Unknown ()] Company: Unknown".
            fused[key] = {
                **result,
                'distance': result.get('distance'),
                'bm25_score': result.get('bm25_score', 0.0),
                'rrf_score': rrf_score,
            }

    # Sort by RRF score descending
    merged = sorted(fused.values(), key=lambda x: x['rrf_score'], reverse=True)
    return merged


# ---------------------------------------------------------------------------
# Improvement 3: Maximum Marginal Relevance (MMR) Diversity
# ---------------------------------------------------------------------------

def mmr_diversify(results: List[Dict], top_k: int = 5, lambda_param: float = 0.7) -> List[Dict]:
    """
    Apply Maximum Marginal Relevance to diversify search results.

    Iteratively selects results that balance relevance (high score) with
    novelty (low similarity to already-selected results). Prevents returning
    5 near-identical chunks from the same document section.

    Uses TF-IDF vectors for lightweight pairwise similarity — no model needed.

    Args:
        results: Pre-scored results (must have 'rerank_score' or 'rrf_score' or 'distance')
        top_k: Number of results to select
        lambda_param: Balance between relevance (1.0) and diversity (0.0).
                      0.7 = favor relevance, still penalize redundancy.

    Returns:
        Diversified subset of results
    """
    if len(results) <= top_k:
        return results

    # Extract texts for similarity computation
    texts = [r['text'] for r in results]

    # Build TF-IDF similarity matrix using simple word-count vectors
    tfidf_matrix = _compute_tfidf_matrix(texts)

    # Get relevance scores (prefer rerank_score > rrf_score > inverse distance)
    relevance_scores = []
    for r in results:
        if 'rerank_score' in r:
            relevance_scores.append(r['rerank_score'])
        elif 'rrf_score' in r:
            relevance_scores.append(r['rrf_score'])
        elif r.get('distance') is not None:
            relevance_scores.append(1.0 - r['distance'])
        else:
            relevance_scores.append(0.5)
    relevance_scores = np.array(relevance_scores)

    # Normalize relevance to [0, 1]
    r_min, r_max = relevance_scores.min(), relevance_scores.max()
    if r_max > r_min:
        relevance_scores = (relevance_scores - r_min) / (r_max - r_min)

    # Precompute norms once. Recomputing both norms inside every pairwise call
    # made this loop the dominant cost of a hybrid search (~88k similarity
    # calls, 24s of a 34s tool call, on a 160-candidate set).
    norms = [math.sqrt(sum(v * v for v in vec.values())) for vec in tfidf_matrix]

    def _sim(i: int, j: int) -> float:
        if norms[i] == 0 or norms[j] == 0:
            return 0.0
        vec_a, vec_b = tfidf_matrix[i], tfidf_matrix[j]
        if len(vec_a) > len(vec_b):
            vec_a, vec_b = vec_b, vec_a
        dot = sum(w * vec_b[t] for t, w in vec_a.items() if t in vec_b)
        return dot / (norms[i] * norms[j])

    # Greedy MMR. Each candidate's similarity to the closest already-selected
    # result is tracked incrementally: after a pick, only similarities to that
    # one new pick need computing — O(k·n) pairs instead of O(k²·n).
    selected_indices = []
    remaining = set(range(len(results)))
    max_sim_to_selected = [0.0] * len(results)

    for _ in range(top_k):
        if not remaining:
            break

        best_idx = max(
            remaining,
            key=lambda i: (
                lambda_param * relevance_scores[i]
                - (1 - lambda_param) * max_sim_to_selected[i]
            ),
        )
        selected_indices.append(best_idx)
        remaining.discard(best_idx)
        for i in remaining:
            s = _sim(i, best_idx)
            if s > max_sim_to_selected[i]:
                max_sim_to_selected[i] = s

    return [results[i] for i in selected_indices]


def _compute_tfidf_matrix(texts: List[str]) -> List[Dict[str, float]]:
    """
    Compute simple TF-IDF vectors for a list of texts.
    Returns a list of {term: tfidf_weight} dicts.
    """

    # Tokenize
    tokenized = [text.lower().split() for text in texts]
    n_docs = len(tokenized)

    # Document frequency
    df = {}
    for tokens in tokenized:
        for term in set(tokens):
            df[term] = df.get(term, 0) + 1

    # IDF
    idf = {term: math.log(n_docs / count) for term, count in df.items()}

    # TF-IDF per document
    tfidf_vectors = []
    for tokens in tokenized:
        tf = {}
        for t in tokens:
            tf[t] = tf.get(t, 0) + 1
        total = len(tokens) if tokens else 1
        vec = {t: (count / total) * idf.get(t, 0) for t, count in tf.items()}
        tfidf_vectors.append(vec)

    return tfidf_vectors


# ---------------------------------------------------------------------------
# Improvement 4: Semantic Relevance Threshold
# ---------------------------------------------------------------------------

def apply_relevance_threshold(
    results: List[Dict],
    min_score: float = -2.0,
    score_key: str = 'rerank_score'
) -> List[Dict]:
    """
    Filter out results below a minimum relevance score.

    Applied as the final pipeline step to prevent feeding the LLM with
    irrelevant chunks that happen to be "least dissimilar."

    The cross-encoder (ms-marco-MiniLM-L-6-v2) outputs logits roughly in
    [-10, +10]. Empirically:
      > 0: likely relevant
      -2 to 0: borderline
      < -2: likely irrelevant

    Args:
        results: Results with score_key field (from cross-encoder re-ranking)
        min_score: Minimum score to keep. Default -2.0 (conservative).
        score_key: Which score field to threshold on.

    Returns:
        Filtered results. When nothing clears the bar, the top result alone,
        copied with `below_threshold: True` — never empty when input is
        non-empty, but never passed off as a match either.
    """
    if not results:
        return results

    filtered = [r for r in results if r.get(score_key, 0) >= min_score]

    # Keep the top result so a caller can show the closest passage, but mark
    # it. Returned unmarked it read as found:true: 339 of 397 companies could
    # never get an empty result, and unanswerable questions were answered
    # from the least-bad chunk (precision 10/32 in the 2026-09 survey).
    if not filtered and results:
        return [{**results[0], 'below_threshold': True}]

    return filtered
