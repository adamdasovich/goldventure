"""
Tool Registry with Progressive Discovery
Implements token-efficient tool discovery as recommended by Anthropic's
"Code execution with MCP: Building more efficient agents" article.

Key optimizations:
1. Progressive disclosure - search tools by query with configurable detail levels
2. On-demand loading - tools loaded only when needed
3. Category-based filtering - load only relevant tool categories
4. Metadata caching - tool definitions cached to avoid regeneration
"""

import re

from typing import Dict, List, Any, Optional, Literal
from functools import lru_cache
from dataclasses import dataclass
from enum import Enum

# Report-type acronyms, boundary-matched. See the DOCUMENTS trigger in
# get_recommended_tools for why these cannot live in the substring list.
_re_report_acronyms = re.compile(r'(?<![a-z0-9])(pea|pfs|dfs|mre)(?![a-z0-9])')


class ToolCategory(Enum):
    """Categories for grouping related tools"""
    MINING = "mining"
    FINANCIAL = "financial"
    MARKET = "market"
    DOCUMENTS = "documents"
    NEWS = "news"
    SEARCH = "search"
    GLOSSARY = "glossary"
    GUIDES = "guides"


class DetailLevel(Enum):
    """How much detail to return about tools"""
    NAME_ONLY = "name_only"           # Just tool names (minimal tokens)
    WITH_DESCRIPTION = "description"   # Name + short description
    FULL_SCHEMA = "full"              # Complete schema (for execution)


@dataclass
class ToolMetadata:
    """Lightweight metadata about a tool (for discovery)"""
    name: str
    category: ToolCategory
    description: str
    keywords: List[str]

    # Words that carry no signal about which tool is wanted. Without this,
    # "get the latest news" would match every tool whose text contains "the".
    _STOP_WORDS = frozenset({
        "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "by",
        "with", "about", "what", "which", "who", "how", "is", "are", "was",
        "get", "find", "show", "list", "me", "my", "this", "that", "any",
    })

    def match_score(self, query: str) -> int:
        """How many meaningful words of `query` appear in this tool's text.

        Word-wise, not whole-phrase. The old check required the entire query
        to be a substring of the name, description or a keyword, so the
        multi-word queries the model naturally writes ("news drill results
        announcements") matched nothing while "news" alone matched ten tools.
        On 2026-09-15 that made the assistant tell a user the platform "does
        not currently have a live news feed" and point them at a competitor,
        with 144,000 news passages indexed behind it.
        """
        haystack = " ".join(
            [self.name.replace("_", " "), self.description, *self.keywords]
        ).lower()
        words = {
            w for w in re.findall(r"[a-z0-9][a-z0-9\-]*", query.lower())
            if w not in self._STOP_WORDS
        }
        if not words:
            return 0
        return sum(1 for w in words if w in haystack)

    def matches_query(self, query: str) -> bool:
        """Check if this tool matches a search query (any meaningful word)."""
        return self.match_score(query) > 0


class ToolRegistry:
    """
    Central registry for all MCP tools with progressive discovery.

    Instead of loading all 22+ tool definitions into Claude's context,
    this registry allows Claude to:
    1. Search for relevant tools by query
    2. Get tool metadata at different detail levels
    3. Only load full schemas when actually needed

    This can reduce token usage by 90%+ for many queries.
    """

    def __init__(self):
        self._tool_metadata: Dict[str, ToolMetadata] = {}
        self._tool_servers: Dict[str, str] = {}  # tool_name -> server_type
        self._server_instances: Dict[str, Any] = {}
        self._full_definitions_cache: Dict[str, Dict] = {}
        self._register_all_tool_metadata()

    def _register_all_tool_metadata(self):
        """Register metadata for all available tools (lightweight, no schemas)"""

        # Mining tools
        self._register_metadata("mining_list_companies", ToolCategory.MINING,
            "List all mining companies with basic info",
            ["companies", "list", "ticker", "exchange", "overview"])

        self._register_metadata("mining_get_company_details", ToolCategory.MINING,
            "Get comprehensive details about a specific mining company",
            ["company", "details", "info", "projects", "management", "contact"])

        self._register_metadata("mining_list_projects", ToolCategory.MINING,
            "List mining projects with filtering options",
            ["projects", "list", "filter", "stage", "country", "commodity"])

        self._register_metadata("mining_get_project_details", ToolCategory.MINING,
            "Get detailed project information including resources and economics",
            ["project", "details", "resources", "economics", "location"])

        # Semantic company discovery. The company_profiles collection was
        # written for a year with no reader anywhere in the codebase.
        self._register_metadata("mining_find_companies_by_description", ToolCategory.MINING,
            "Find companies by what they do, described in plain language, when you have no name or ticker",
            ["who is exploring", "companies working on", "find companies", "which companies", "semantic", "describe", "similar companies", "screener"])

        self._register_metadata("mining_get_total_resources", ToolCategory.MINING,
            "Calculate total gold/silver/copper resources across projects",
            ["resources", "total", "gold", "silver", "copper", "ounces", "aggregate"])

        # Financial tools
        self._register_metadata("financial_get_market_data", ToolCategory.FINANCIAL,
            "Get stock price, market cap, volume for a company",
            ["price", "stock", "market cap", "volume", "shares", "quote"])

        self._register_metadata("financial_list_financings", ToolCategory.FINANCIAL,
            "List capital raises and financings",
            ["financing", "capital", "raise", "placement", "offering"])

        self._register_metadata("financial_get_company_financings", ToolCategory.FINANCIAL,
            "Get complete financing history for a company",
            ["financing", "history", "capital", "raised", "company"])

        self._register_metadata("financial_list_investors", ToolCategory.FINANCIAL,
            "List institutional and major investors",
            ["investors", "institutional", "ownership", "shareholders"])

        self._register_metadata("financial_compare_market_caps", ToolCategory.FINANCIAL,
            "Compare market caps and valuations across companies",
            ["compare", "market cap", "valuation", "ranking"])

        self._register_metadata("financial_top_movers", ToolCategory.FINANCIAL,
            "Find top stock price movers (gainers/losers) across ALL companies by percentage change",
            ["movers", "gainers", "losers", "price change", "percentage", "performance", "moved", "biggest", "top"])

        self._register_metadata("financial_financing_analytics", ToolCategory.FINANCIAL,
            "Get aggregate financing statistics and trends",
            ["analytics", "trends", "statistics", "financing", "aggregate"])

        # Real-time market tools
        self._register_metadata("alphavantage_get_quote", ToolCategory.MARKET,
            "Get real-time stock quote for any ticker",
            ["quote", "real-time", "price", "live", "current"])

        self._register_metadata("alphavantage_get_intraday", ToolCategory.MARKET,
            "Get intraday price data (1min to 60min intervals)",
            ["intraday", "minute", "hourly", "price", "historical"])

        self._register_metadata("alphavantage_get_daily", ToolCategory.MARKET,
            "Get daily historical price data",
            ["daily", "historical", "price", "chart", "history"])

        # Document tools
        self._register_metadata("document_process_ni43101_hybrid", ToolCategory.DOCUMENTS,
            "Process NI 43-101 technical reports",
            ["document", "NI 43-101", "report", "process", "extract", "technical"])

        self._register_metadata("document_extract_resource_tables", ToolCategory.DOCUMENTS,
            "Extract resource tables from documents",
            ["table", "extract", "resources", "document"])

        self._register_metadata("document_extract_economics_hybrid", ToolCategory.DOCUMENTS,
            "Extract economic data (NPV, IRR, capex, opex)",
            ["economics", "NPV", "IRR", "capex", "opex", "extract"])

        # NI 43-101 report database-access tools
        self._register_metadata("reports_vector_search", ToolCategory.DOCUMENTS,
            "Semantic vector search over stored NI 43-101 technical reports",
            ["NI 43-101", "vector", "semantic", "search", "report", "technical",
             "resource", "drilling", "metallurgy", "relevance"])

        self._register_metadata("reports_search_technical", ToolCategory.DOCUMENTS,
            "Structured search of stored technical reports by company, project, date, commodity",
            ["NI 43-101", "report", "technical", "find", "company", "project",
             "commodity", "date", "list", "documents"])

        # Financial filings (annual reports, quarterly statements, MD&A)
        self._register_metadata("reports_financials_list", ToolCategory.FINANCIAL,
            "List a company's annual reports, financial statements and MD&A by fiscal period",
            ["financial statements", "annual report", "quarterly", "MD&A", "MDA",
             "filings", "SEDAR", "fiscal year", "quarter", "period", "list", "which periods"])

        self._register_metadata("reports_financials_search", ToolCategory.FINANCIAL,
            "Semantic search inside financial statements and MD&A, scoped to a statement section",
            ["balance sheet", "cash flow", "income statement", "MD&A", "liquidity",
             "working capital", "going concern", "related party", "share data",
             "net loss", "cash position", "financial statements", "notes", "search"])

        # Insider activity (SEDI via TMX Money) — mcp_servers/insiders_tools.py
        self._register_metadata(
            "insiders_company_summary", ToolCategory.MARKET,
            "Insider buying vs selling at one company from SEDI filings: 30/90/365-day windows, "
            "placement take-up, latest filings",
            ["insider", "insiders", "SEDI", "insider buying", "insider selling", "management buying",
             "directors buying", "insider trades", "insider activity", "open market"],
        )
        self._register_metadata(
            "insiders_recent_buying", ToolCategory.MARKET,
            "Companies whose insiders are net buyers or sellers on the open market over a window, "
            "with cluster buys",
            ["insider", "insiders", "SEDI", "insider buying", "cluster buying", "net buyers",
             "net sellers", "who is buying", "insider board", "management buying"],
        )
        self._register_metadata(
            "insiders_search_insider", ToolCategory.MARKET,
            "One insider's filings across every company they are an insider of",
            ["insider", "SEDI", "director", "officer", "person", "who is", "insider of",
             "filings by", "bought", "sold"],
        )
        self._register_metadata("reports_get_content", ToolCategory.DOCUMENTS,
            "Fetch full content or accessible URL for a stored report by document_id",
            ["NI 43-101", "report", "content", "fetch", "retrieve", "document",
             "full text", "url", "document_id"])

        # Insights / analytics tools (historical-data analysis)
        self._register_metadata("insights_compare_stock_performance", ToolCategory.MARKET,
            "Compare % stock price performance across multiple companies over a window",
            ["compare", "stock", "performance", "price", "% change", "movement",
             "versus", "vs", "ranking", "volatility", "best", "worst"])

        self._register_metadata("insights_catalyst_impact", ToolCategory.MARKET,
            "Event study: how a company's share price reacts to each type of news",
            ["catalyst", "event study", "news impact", "price reaction", "drill",
             "moves the stock", "news", "reaction"])

        self._register_metadata("insights_project_due_diligence", ToolCategory.DOCUMENTS,
            "RAG due-diligence Q&A across a company's NI 43-101 technical reports",
            ["due diligence", "DD", "technical", "NI 43-101", "metallurgy",
             "geology", "permitting", "report", "question"])

        self._register_metadata("insights_resource_growth", ToolCategory.MINING,
            "Track how a company's mineral resource estimates evolved over time",
            ["resource", "growth", "estimate", "ounces", "grade", "tonnes",
             "history", "trend", "NI 43-101"])

        self._register_metadata("insights_economic_rerate", ToolCategory.MINING,
            "Re-rate a project's PEA/PFS/FS economics at today's gold price",
            ["economic", "rerate", "re-rate", "NPV", "PEA", "feasibility",
             "gold price", "valuation", "study", "IRR"])

        self._register_metadata("insights_daily_briefing", ToolCategory.NEWS,
            "Digest of recent price, news, financing and document activity for a watchlist",
            ["briefing", "watchlist", "digest", "summary", "recent", "daily",
             "my companies", "update"])

        self._register_metadata("insights_unusual_activity", ToolCategory.MARKET,
            "Detect unusual trading-volume spikes for a company and cross-reference news",
            ["unusual", "volume", "spike", "abnormal", "accumulation",
             "trading activity", "anomaly"])

        self._register_metadata("insights_dilution_history", ToolCategory.FINANCIAL,
            "Show a company's share-dilution history and warrant overhang from financings",
            ["dilution", "shares issued", "warrant", "overhang", "financing",
             "shareholders", "share count"])

        self._register_metadata("insights_capital_flow", ToolCategory.FINANCIAL,
            "Aggregate sector financing activity into monthly capital-flow trends",
            ["capital flow", "financing trends", "sector", "raised", "monthly",
             "capital raising", "money flowing"])

        self._register_metadata("insights_peer_valuation", ToolCategory.MINING,
            "Rank companies by market cap per contained resource ounce",
            ["valuation", "peer", "cheap", "undervalued", "per ounce", "EV/oz",
             "market cap per ounce", "screener", "comparison"])

        # Search/RAG tools
        self._register_metadata("search_documents", ToolCategory.SEARCH,
            "Semantic search across processed documents",
            ["search", "semantic", "documents", "RAG", "query"])

        self._register_metadata("get_document_context", ToolCategory.SEARCH,
            "Get formatted context for answering questions with citations",
            ["context", "citations", "answer", "documents"])

        # News tools
        self._register_metadata("get_latest_news_releases", ToolCategory.NEWS,
            "Get latest news releases for a company",
            ["news", "latest", "releases", "press", "announcements"])

        self._register_metadata("search_news_releases", ToolCategory.NEWS,
            "Search news releases by keyword or topic",
            ["news", "search", "keyword", "topic"])

        self._register_metadata("get_news_by_date_range", ToolCategory.NEWS,
            "Get news within a specific date range",
            ["news", "date", "range", "historical"])

        self._register_metadata("get_recent_news_all_companies", ToolCategory.NEWS,
            "Get recent news across ALL companies - shows which companies have news this week/today",
            ["news", "recent", "all", "companies", "this week", "today", "aggregate", "cross-company"])

        self._register_metadata("search_news_all_companies", ToolCategory.NEWS,
            "Search news by keyword across ALL companies - find PEA, NI 43-101, drill results, financings industry-wide",
            ["news", "search", "all", "companies", "keyword", "PEA", "NI 43-101", "feasibility", "drill", "resource", "financing", "cross-company"])

        # Semantic search over news release CONTENT. The tools above search
        # news by keyword in Postgres; these two query the news_chunks vector
        # collection, which held 21,000+ embeddings that no registered tool
        # could reach.
        self._register_metadata("search_news_content", ToolCategory.NEWS,
            "Semantic search across the full text of news releases — finds "
            "releases by meaning, not just keyword",
            ["news", "semantic", "search", "content", "meaning", "vector",
             "what did they say", "announcement", "release", "topic"])

        self._register_metadata("get_news_context", ToolCategory.NEWS,
            "Get formatted news-release context with citations for answering "
            "a question",
            ["news", "context", "citations", "answer", "question", "quote",
             "evidence", "what happened"])

        # Industry-wide context: metals prices and trade press. Neither
        # MetalPrice nor NewsArticle had any tool reading it, so the assistant
        # could not say what gold was doing or what the sector press was
        # reporting.
        self._register_metadata("industry_get_metal_prices", ToolCategory.MARKET,
            "Current spot prices for gold, silver, copper, lithium, uranium "
            "and the other tracked metals",
            ["gold price", "silver", "copper", "lithium", "uranium", "metal",
             "spot", "commodity", "bullion", "price of gold"])

        self._register_metadata("industry_metal_price_history", ToolCategory.MARKET,
            "Daily price history for one metal over a window",
            ["metal", "history", "trend", "gold", "copper", "chart",
             "over time", "moved"])

        self._register_metadata("industry_latest_news", ToolCategory.NEWS,
            "Recent mining-industry news from trade press (not company "
            "releases)",
            ["industry news", "sector", "trade press", "mining.com",
             "northern miner", "what is happening", "headlines"])

        self._register_metadata("industry_search_news", ToolCategory.NEWS,
            "Search industry trade-press articles by keyword",
            ["industry", "search", "sector news", "article", "coverage",
             "keyword", "trade press"])

        # Glossary tools
        self._register_metadata("glossary_search", ToolCategory.GLOSSARY,
            "Search for mining industry glossary term definitions",
            ["glossary", "definition", "term", "NI 43-101", "technical", "terminology"])

        self._register_metadata("glossary_list_by_category", ToolCategory.GLOSSARY,
            "List all glossary terms in a specific category",
            ["glossary", "category", "list", "reporting", "geology", "finance"])

        self._register_metadata("glossary_list_all", ToolCategory.GLOSSARY,
            "List all available glossary terms",
            ["glossary", "all", "overview", "terms"])

        # Educational guides (/guides/* pages). Until 2026-09-16 the guides
        # were hardcoded Next.js pages that nothing in the backend could read,
        # so the assistant answered "how do I read a 43-101" from general
        # knowledge and never linked the site's own explainer.
        self._register_metadata("guides_search", ToolCategory.GUIDES,
            "Search the platform's educational guides (how to read an NI 43-101, "
            "drill results, grade units, resource categories, financings, "
            "warrants, flow-through, TSXV, evaluating juniors) — returns passages "
            "with the guide URL",
            ["guide", "guides", "how to", "how do i", "explain", "explained",
             "understand", "interpret", "read", "beginner", "tutorial", "learn",
             "what does", "mean", "drill results", "grade", "g/t", "warrant",
             "flow-through", "private placement", "tsxv", "evaluate", "43-101",
             "inferred", "indicated", "measured", "uranium", "critical minerals",
             "newsletter", "subscription agreement"])

        self._register_metadata("guides_list", ToolCategory.GUIDES,
            "List every educational guide with title, URL and section headings",
            ["guide", "guides", "list", "reading", "recommend", "learn",
             "resources", "articles", "what guides"])

        self._register_metadata("guides_get_section", ToolCategory.GUIDES,
            "Read a whole guide or one named section of it",
            ["guide", "section", "full text", "read", "chapter", "table",
             "worked example"])

    def _register_metadata(self, name: str, category: ToolCategory,
                          description: str, keywords: List[str]):
        """Register tool metadata"""
        self._tool_metadata[name] = ToolMetadata(
            name=name,
            category=category,
            description=description,
            keywords=keywords
        )
        self._tool_servers[name] = self.server_for(name)

    # Tools whose name does not imply their server. Consulted before any
    # prefix rule, because prefix guessing got these wrong: every one of them
    # starts with "search_" or "get_", so the document_search branch claimed
    # them and search_news_releases / search_news_all_companies resolved to a
    # server that has no such tool — they returned "Unknown tool" to Claude.
    EXPLICIT_SERVERS = {
        "search_news_releases": "news_release",
        "search_news_all_companies": "news_release",
        "search_news_content": "news_content",
        "get_news_context": "news_content",
        # Lives on NewsContentProcessor; the '"news" in name' rule routed it
        # to news_release, which answers "Unknown tool"
        "process_company_news": "news_content",
        "search_documents": "document_search",
        "get_document_context": "document_search",
    }

    @classmethod
    def server_for(cls, name: str) -> Optional[str]:
        """Which server owns a tool. The one place that decides."""
        if name in cls.EXPLICIT_SERVERS:
            return cls.EXPLICIT_SERVERS[name]
        if name.startswith("industry_"):
            return "industry"
        if name.startswith("insiders_"):
            return "insiders"
        if name.startswith("insights_"):
            return "insights"
        if name.startswith("reports_"):
            return "ni43101_reports"
        if name.startswith("mining_"):
            return "mining"
        if name.startswith("financial_"):
            return "financial"
        if name.startswith("alphavantage_"):
            return "alpha_vantage"
        if name.startswith("document_"):
            return "document_processor"
        if name.startswith("glossary_"):
            return "glossary"
        if name.startswith("guides_"):
            return "guides"
        if "news" in name:
            return "news_release"
        if name.startswith("search_") or name.startswith("get_document_"):
            return "document_search"
        return None

    def search_tools(self, query: str = None,
                    category: ToolCategory = None,
                    detail_level: DetailLevel = DetailLevel.WITH_DESCRIPTION,
                    limit: int = 10) -> Dict:
        """
        Search for tools matching a query or category.

        This is the primary progressive discovery method. Claude can call this
        to find relevant tools without loading all tool schemas.

        Args:
            query: Search query (searches name, description, keywords)
            category: Filter by tool category
            detail_level: How much detail to return
            limit: Maximum number of tools to return

        Returns:
            Dict with matching tools at requested detail level
        """
        scored = []

        for name, metadata in self._tool_metadata.items():
            # Filter by category if specified
            if category and metadata.category != category:
                continue

            # Filter by query if specified; keep the score so the best
            # matches survive the limit rather than registration order.
            score = metadata.match_score(query) if query else 0
            if query and score == 0:
                continue

            scored.append((score, metadata))

        # Best matches first (stable, so ties keep registration order), then limit
        scored.sort(key=lambda pair: -pair[0])
        matching_tools = [m for _, m in scored][:limit]

        # Format based on detail level
        if detail_level == DetailLevel.NAME_ONLY:
            return {
                "tools": [t.name for t in matching_tools],
                "total_found": len(matching_tools),
                "hint": "Use get_tool_schema to get full details for a specific tool"
            }

        elif detail_level == DetailLevel.WITH_DESCRIPTION:
            return {
                "tools": [
                    {"name": t.name, "description": t.description, "category": t.category.value}
                    for t in matching_tools
                ],
                "total_found": len(matching_tools),
                "hint": "Use get_tool_schema to get full schema for execution"
            }

        else:  # FULL_SCHEMA
            return {
                "tools": [
                    self.get_tool_schema(t.name)
                    for t in matching_tools
                ],
                "total_found": len(matching_tools)
            }

    def get_tool_schema(self, tool_name: str) -> Optional[Dict]:
        """
        Get the full schema for a specific tool (for execution).

        This loads the complete tool definition only when needed.
        """
        if tool_name not in self._tool_metadata:
            return None

        # Check cache first
        if tool_name in self._full_definitions_cache:
            return self._full_definitions_cache[tool_name]

        # Load from appropriate server (lazy loading)
        server_type = self._tool_servers.get(tool_name)
        if not server_type:
            return None

        # Get tool definition from server
        server = self._get_server_instance(server_type)
        if server:
            for tool_def in server.get_tool_definitions():
                if tool_def.get('name') == tool_name:
                    self._full_definitions_cache[tool_name] = tool_def
                    return tool_def

        return None

    def _get_server_instance(self, server_type: str, company_id: int = None, user=None):
        """Lazy load server instances"""
        cache_key = f"{server_type}_{company_id}"

        if cache_key not in self._server_instances:
            if server_type == "mining":
                from mcp_servers.mining_data import MiningDataServer
                self._server_instances[cache_key] = MiningDataServer(company_id, user)
            elif server_type == "financial":
                from mcp_servers.financial_data import FinancialDataServer
                self._server_instances[cache_key] = FinancialDataServer(company_id, user)
            elif server_type == "alpha_vantage":
                from mcp_servers.alpha_vantage import AlphaVantageServer
                self._server_instances[cache_key] = AlphaVantageServer(company_id, user)
            elif server_type == "document_processor":
                from mcp_servers.document_processor_hybrid import HybridDocumentProcessor
                self._server_instances[cache_key] = HybridDocumentProcessor(company_id, user)
            elif server_type == "document_search":
                from mcp_servers.document_search import DocumentSearchServer
                self._server_instances[cache_key] = DocumentSearchServer(company_id, user)
            elif server_type == "ni43101_reports":
                from mcp_servers.ni43101_reports import NI43101ReportsServer
                self._server_instances[cache_key] = NI43101ReportsServer(company_id, user)
            elif server_type == "insiders":
                from mcp_servers.insiders_tools import InsidersToolsServer
                self._server_instances[cache_key] = InsidersToolsServer(company_id, user)
            elif server_type == "insights":
                from mcp_servers.insights_tools import InsightsToolsServer
                self._server_instances[cache_key] = InsightsToolsServer(company_id, user)
            elif server_type == "news_release":
                from mcp_servers.news_release_server import NewsReleaseServer
                self._server_instances[cache_key] = NewsReleaseServer(company_id, user)
            elif server_type == "glossary":
                from mcp_servers.glossary_server import GlossaryServer
                self._server_instances[cache_key] = GlossaryServer(company_id, user)
            elif server_type == "guides":
                from mcp_servers.guide_server import GuideServer
                self._server_instances[cache_key] = GuideServer(company_id, user)
            elif server_type == "industry":
                from mcp_servers.industry_data import IndustryDataServer
                self._server_instances[cache_key] = IndustryDataServer(company_id, user)
            elif server_type == "news_content":
                from mcp_servers.news_content_processor import NewsContentProcessor
                self._server_instances[cache_key] = NewsContentProcessor(company_id, user)

        return self._server_instances.get(cache_key)

    def get_tools_for_categories(self, categories: List[ToolCategory],
                                  company_id: int = None, user=None) -> List[Dict]:
        """
        Get full tool definitions for specific categories only.

        This is useful when the context makes it clear which tools are relevant.
        For example, if user asks about stock prices, only load financial/market tools.
        """
        tools = []

        for name, metadata in self._tool_metadata.items():
            if metadata.category in categories:
                schema = self.get_tool_schema(name)
                if schema:
                    tools.append(schema)

        return tools

    def get_recommended_tools(self, user_query: str) -> List[str]:
        """
        Analyze user query and recommend which tool categories to load.

        This helps the ClaudeClient decide which tools to include in the context.
        """
        query_lower = user_query.lower()
        recommended_categories = set()

        # Mining-related keywords
        if any(kw in query_lower for kw in ["company", "companies", "project", "resource",
                                            "gold", "silver", "copper", "mine", "mining",
                                            "ounces", "tonnes", "grade"]):
            recommended_categories.add(ToolCategory.MINING)

        # Financial keywords
        if any(kw in query_lower for kw in ["price", "stock", "market cap", "financing",
                                            "investor", "capital", "shares", "valuation",
                                            "trading", "volume"]):
            recommended_categories.add(ToolCategory.FINANCIAL)

        # Real-time market keywords
        if any(kw in query_lower for kw in ["quote", "real-time", "live", "intraday",
                                            "current price", "today's price"]):
            recommended_categories.add(ToolCategory.MARKET)

        # Document keywords.
        #
        # "43-101" without the "ni " prefix, plus the report-type vocabulary
        # users actually type. "Give me the highlights of Nobel Resources
        # latest 43-101" matched nothing in the original list — the query was
        # answered with MINING + NEWS tools only, and the assistant reported
        # that no technical report existed the morning after one was ingested.
        # The report tools were reachable the whole time; the model was never
        # handed them and had no reason to go looking.
        if any(kw in query_lower for kw in ["document", "report", "ni 43-101", "technical",
                                            "technical report",
                                            "extract", "process", "pdf",
                                            "43-101", "43 101", "feasibility",
                                            "resource estimate", "mineral reserve",
                                            "scoping study",
                                            "preliminary economic assessment",
                                            "economic assessment"]):
            recommended_categories.add(ToolCategory.DOCUMENTS)
        # Report-type acronyms need word boundaries, not substring matching:
        # bare 'pea' in a substring check fires on 'appear' and 'peak', 'mre'
        # on 'more' — the same trap the flag-detection keywords hit before
        # moving to boundary regexes. A user who says "the latest PEA" gets
        # the document tools; one asking where the market appears to peak
        # does not.
        if _re_report_acronyms.search(query_lower):
            recommended_categories.add(ToolCategory.DOCUMENTS)

        # Search/RAG keywords
        if any(kw in query_lower for kw in ["search", "find", "look for", "drilling",
                                            "metallurgy", "geology", "infrastructure"]):
            recommended_categories.add(ToolCategory.SEARCH)

        # News keywords
        # "drill", "intercept", "reported", "this week" and the rest were
        # missing: "which gold companies reported drill results this week"
        # preloaded MINING only, so the model had to discover the news tools
        # in extra round trips (four of them, 49s, on 2026-09-15).
        if any(kw in query_lower for kw in ["news", "release", "announcement", "announce",
                                            "press", "latest", "recent", "drill",
                                            "intercept", "reported", "this week",
                                            "last week", "today", "yesterday",
                                            "update", "what's new", "whats new"]):
            recommended_categories.add(ToolCategory.NEWS)

        # Glossary keywords
        if any(kw in query_lower for kw in ["what is", "define", "definition", "glossary",
                                            "term", "meaning", "explain", "ni 43-101",
                                            "indicated resource", "feasibility"]):
            recommended_categories.add(ToolCategory.GLOSSARY)

        # Guide keywords: conceptual / how-to phrasing, plus the topics the
        # guides actually cover. Overlaps the glossary list on purpose — a
        # "what is a warrant" question wants the one-line definition AND the
        # guide that explains how to value it.
        if any(kw in query_lower for kw in ["how do i", "how to", "how does", "how should",
                                            "explain", "explained", "understand",
                                            "interpret", "guide", "beginner", "learn",
                                            "what does", "what is", "what are", "mean",
                                            "good or bad", "is it good", "worth",
                                            "read a", "read an", "evaluate", "assess",
                                            "warrant", "flow-through", "flow through",
                                            "private placement", "subscription agreement",
                                            "g/t", "grade", "drill result", "intercept",
                                            "inferred", "indicated", "measured",
                                            "tsxv", "venture exchange", "uranium",
                                            "critical mineral", "newsletter", "43-101"]):
            recommended_categories.add(ToolCategory.GUIDES)

        # If no specific categories detected, return common ones
        if not recommended_categories:
            recommended_categories = {ToolCategory.MINING, ToolCategory.FINANCIAL}

        return list(recommended_categories)


# Singleton instance
_registry = None

def get_registry() -> ToolRegistry:
    """Get the global tool registry instance"""
    global _registry
    if _registry is None:
        _registry = ToolRegistry()
    return _registry
