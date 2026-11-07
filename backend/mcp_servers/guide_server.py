"""
Guide MCP Server
Gives the assistant the educational guides published under /guides/*, and
since 2026-11-07 the site's other written pages (Guide.kind: the index
methodology, tool help, product pages, FAQs, the privacy policy).

Rows come from `manage.py import_guides` (core/management/commands), which
fetches the rendered pages and stores their text on Guide; the vectors live in
the guide_chunks ChromaDB collection (RAGManager.search_guides). Every result
carries the guide's title and URL so the assistant can link the reader to the
full page rather than paraphrasing all of it.
"""

import re
from typing import Dict, List

from django.db.models import Q

from core.models import Guide


_WORD = re.compile(r"[a-z0-9][a-z0-9\-']+")
_STOP = frozenset({
    "the", "and", "for", "with", "what", "how", "does", "are", "is", "of",
    "to", "in", "on", "a", "an", "do", "i", "my", "me", "you", "can", "mean",
    "means", "explain", "about", "should", "when", "why", "which", "this",
})


class GuideServer:
    """MCP server for searching and reading the educational guides"""

    def __init__(self, company_id: int = None, user=None):
        self.company_id = company_id
        self.user = user
        self._rag_manager = None

    @property
    def rag_manager(self):
        # Lazy like every other server: the shared RAGManager pulls in the
        # embedding stack, and a guides_list call should not pay for it.
        if self._rag_manager is None:
            from .rag_utils import get_rag_manager
            self._rag_manager = get_rag_manager()
        return self._rag_manager

    # ------------------------------------------------------------------
    # Tool definitions
    # ------------------------------------------------------------------

    def get_tool_definitions(self) -> List[Dict]:
        return [
            {
                "name": "guides_search",
                "description": (
                    "Search the platform's own written pages. Guides (kind 'guide'): plain-English "
                    "explainers on how to read an NI 43-101 report, interpret drill results, gold "
                    "grade units, inferred vs indicated vs measured resources, how juniors raise "
                    "money, private placements and warrants, flow-through shares, TSXV mechanics, "
                    "evaluating junior mining stocks, uranium juniors, critical minerals, mining "
                    "newsletters, subscription agreements, data exports and the JMI index. Site "
                    "pages: the JMI index methodology ('methodology'), what each investor tool does "
                    "and how to read it ('tool'), pricing and plans, the platform tour and feature "
                    "explainers ('product'), how to read the insider and financing boards ('faq'), "
                    "the privacy policy ('policy'). Use this for 'how do I', 'what does X mean', "
                    "'explain', 'which tool', 'how is the index built', 'what does a plan include' "
                    "and other conceptual, educational or product questions. Returns the most "
                    "relevant passages with the page title, kind and URL — always give the reader "
                    "the URL so they can read the full page."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The question or topic, in natural language (e.g. 'how is grade converted from g/t to oz/t')",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Passages to return (default 4, max 8)",
                            "default": 4,
                        },
                        "slug": {
                            "type": "string",
                            "description": "Optional: restrict to one page by slug (from an earlier result)",
                        },
                        "kind": {
                            "type": "string",
                            "enum": ["guide", "methodology", "tool", "product", "faq", "policy"],
                            "description": "Optional: restrict to one kind of page",
                        },
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "guides_list",
                "description": (
                    "List every educational guide on the platform with its title, URL, one-line "
                    "description and section headings. Use to recommend reading, to find the "
                    "right slug for guides_get_section, or when the user asks what guides exist."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "include_sections": {
                            "type": "boolean",
                            "description": "Include each guide's section headings (default true)",
                            "default": True,
                        }
                    },
                },
            },
            {
                "name": "guides_get_section",
                "description": (
                    "Read one guide in full or a single named section of it. Use after "
                    "guides_search or guides_list when a passage is not enough and the exact "
                    "wording, a table, or a full worked example is needed."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "slug": {
                            "type": "string",
                            "description": "Guide slug, e.g. 'gold-grade-explained'",
                        },
                        "heading": {
                            "type": "string",
                            "description": "Optional section heading (case-insensitive, partial match). Omit for the whole guide.",
                        },
                    },
                    "required": ["slug"],
                },
            },
        ]

    def execute_tool(self, tool_name: str, parameters: Dict) -> Dict:
        if tool_name == "guides_search":
            return self._search(parameters)
        if tool_name == "guides_list":
            return self._list(parameters)
        if tool_name == "guides_get_section":
            return self._get_section(parameters)
        return {
            "error": f"Unknown tool: {tool_name}",
            "available_tools": [t["name"] for t in self.get_tool_definitions()],
        }

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------

    def _search(self, params: Dict) -> Dict:
        query = (params.get("query") or "").strip()
        if not query:
            return {"error": "query is required", "results": []}
        max_results = max(1, min(int(params.get("max_results") or 4), 8))
        slug = (params.get("slug") or "").strip() or None
        kind = (params.get("kind") or "").strip() or None

        results: List[Dict] = []
        source = "semantic"
        try:
            # A kind is filtered here against the table (vectors written
            # before 2026-11-07 carry no kind), so ask for more to filter from.
            hits = self.rag_manager.search_guides(query, n_results=max_results * (3 if kind else 1), slug=slug)
        except Exception as exc:  # noqa: BLE001
            hits = []
            source = f"keyword (vector search unavailable: {type(exc).__name__})"

        kinds = dict(Guide.objects.filter(is_active=True).values_list("slug", "kind"))
        for hit in hits:
            if hit.get("slug") and hit["slug"] not in kinds:
                continue  # deactivated page whose vectors were not cleaned up
            hit_kind = kinds.get(hit.get("slug"), "guide")
            if kind and hit_kind != kind:
                continue
            results.append({
                "guide": hit.get("title"),
                "kind": hit_kind,
                "url": hit.get("url"),
                "slug": hit.get("slug"),
                "passage": hit["text"],
                "relevance": round(hit["rerank_score"], 3) if hit.get("rerank_score") is not None else None,
            })
            if len(results) >= max_results:
                break

        # Keyword fallback: exact terms the embedding may blur ("2.5 g/t",
        # "four-month hold"), or a cold guide_chunks collection.
        if not results:
            source = "keyword" if source == "semantic" else source
            results = self._keyword_search(query, max_results, slug, kind)

        if not results:
            return {
                "found": False,
                "query": query,
                "message": ("No guide or site page covers this. Answer from general knowledge and say the "
                            "platform has no page on it."),
                "results": [],
            }

        return {
            "found": True,
            "query": query,
            "search": source,
            "count": len(results),
            "results": results,
            "note": ("These are the platform's own pages (guides, the index methodology, tool help, product "
                     "pages, FAQs, the privacy policy), not company filings. Link the URL when you use one."),
        }

    def _keyword_search(self, query: str, max_results: int, slug: str = None, kind: str = None) -> List[Dict]:
        terms = [w for w in _WORD.findall(query.lower()) if w not in _STOP and len(w) > 2]
        if not terms:
            return []
        qs = Guide.objects.filter(is_active=True)
        if slug:
            qs = qs.filter(slug=slug)
        if kind:
            qs = qs.filter(kind=kind)

        cond = Q()
        for term in terms:
            cond |= Q(body_text__icontains=term) | Q(title__icontains=term)
        qs = qs.filter(cond)

        scored = []
        for guide in qs:
            lower = guide.body_text.lower()
            score = sum(lower.count(t) for t in terms)
            if score:
                scored.append((score, guide))
        scored.sort(key=lambda pair: pair[0], reverse=True)

        out = []
        for score, guide in scored[:max_results]:
            out.append({
                "guide": guide.title,
                "kind": guide.kind,
                "url": guide.url,
                "slug": guide.slug,
                "passage": self._best_window(guide.body_text, terms),
                "relevance": None,
            })
        return out

    @staticmethod
    def _best_window(text: str, terms: List[str], width: int = 900) -> str:
        """The ~width-char window around the densest cluster of query terms."""
        lower = text.lower()
        positions = sorted(p for t in terms for p in _find_all(lower, t))
        if not positions:
            return text[:width]
        best_start, best_count = positions[0], 0
        j = 0
        for i, start in enumerate(positions):
            while positions[j] < start - width:
                j += 1
            count = i - j + 1
            if count > best_count:
                best_count, best_start = count, positions[j]
        lo = max(0, best_start - 100)
        window = text[lo:lo + width]
        return ("…" if lo else "") + window.strip() + ("…" if lo + width < len(text) else "")

    def _list(self, params: Dict) -> Dict:
        include_sections = params.get("include_sections", True)
        guides = []
        for guide in Guide.objects.filter(is_active=True).order_by("title"):
            item = {
                "title": guide.title,
                "kind": guide.kind,
                "slug": guide.slug,
                "url": guide.url,
                "description": guide.description,
                "word_count": guide.word_count,
            }
            if include_sections:
                item["sections"] = [s["heading"] for s in guide.sections if s.get("heading")]
            guides.append(item)
        if not guides:
            return {"count": 0, "guides": [], "message": "No guides imported yet (run manage.py import_guides)."}
        return {"count": len(guides), "guides": guides}

    def _get_section(self, params: Dict) -> Dict:
        slug = (params.get("slug") or "").strip()
        heading = (params.get("heading") or "").strip().lower()
        guide = Guide.objects.filter(slug=slug, is_active=True).first()
        if guide is None:
            return {
                "error": f"No guide with slug '{slug}'",
                "available": list(Guide.objects.filter(is_active=True).values_list("slug", flat=True)),
            }

        base = {"guide": guide.title, "kind": guide.kind, "url": guide.url, "slug": guide.slug}
        if not heading:
            return {**base, "sections": self._quoted(guide, guide.sections), "word_count": guide.word_count}

        matches = [s for s in guide.sections if heading in (s.get("heading") or "").lower()]
        if not matches:
            return {
                **base,
                "error": f"No section matching '{params.get('heading')}'",
                "available_sections": [s.get("heading") for s in guide.sections if s.get("heading")],
            }
        return {**base, "sections": self._quoted(guide, matches)}

    @staticmethod
    def _quoted(guide, sections):
        """Section text delimited as quoted source material (2026-10-24):
        the guides are the platform's own pages, but the model reads them
        through the same tool-result channel as scraped text."""
        from .data_filter import source_block
        return [
            {**s, "text": source_block(s.get("text") or "", url=guide.url, title=s.get("heading") or guide.title)}
            if isinstance(s, dict) else s
            for s in (sections or [])
        ]


def _find_all(haystack: str, needle: str):
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            return
        yield idx
        start = idx + len(needle)
