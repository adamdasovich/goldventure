"""
Claude API Client with MCP Integration
Handles conversation management and tool calling
"""

import anthropic
from datetime import datetime
from django.conf import settings
from typing import List, Dict, Any
from mcp_servers.mining_data import MiningDataServer
from mcp_servers.financial_data import FinancialDataServer
from mcp_servers.alpha_vantage import AlphaVantageServer
from mcp_servers.document_processor_hybrid import HybridDocumentProcessor
from mcp_servers.document_search import DocumentSearchServer
from mcp_servers.news_release_server import NewsReleaseServer
from mcp_servers.news_content_processor import NewsContentProcessor
from mcp_servers.ni43101_reports import NI43101ReportsServer
from mcp_servers.insights_tools import InsightsToolsServer
from mcp_servers.insiders_tools import InsidersToolsServer
from mcp_servers.people_tools import PeopleToolsServer
from mcp_servers.socrates_tools import SocratesToolsServer
from mcp_servers.tool_registry import get_registry

# The assistant's model. Sonnet 5 from 2026-09-15 (was claude-sonnet-4-6):
# current generation, lower per-token price. Non-dated alias on purpose;
# dated snapshots retire and 404 (see memory note claude-model-ids).
ASSISTANT_MODEL = "claude-sonnet-5"



class ClaudeClient:
    """
    Wrapper around Anthropic Claude API with MCP integration.
    Handles conversation management and tool calling.
    """

    def __init__(self, company_id: int = None, user=None):
        """
        Initialize Claude client with MCP servers.

        Args:
            company_id: Company context for MCP servers (optional)
            user: Django User for permissions
        """
        self.client = anthropic.Anthropic(
            api_key=settings.ANTHROPIC_API_KEY
        )
        self.company_id = company_id
        self.user = user

        # Initialize MCP servers
        self.mining_server = MiningDataServer(company_id, user)
        self.financial_server = FinancialDataServer(company_id, user)
        self.alpha_vantage_server = AlphaVantageServer(company_id, user)
        self.document_processor = HybridDocumentProcessor(company_id, user)
        self.document_search = DocumentSearchServer(company_id, user)
        self.news_release_server = NewsReleaseServer(company_id, user)
        self.news_content_processor = NewsContentProcessor(company_id, user)
        self.ni43101_reports_server = NI43101ReportsServer(company_id, user)
        self.insights_server = InsightsToolsServer(company_id, user)
        self.insiders_server = InsidersToolsServer(company_id, user)
        self.people_server = PeopleToolsServer(company_id, user)
        self.socrates_server = SocratesToolsServer(company_id, user)

        # Map tool name prefixes to servers
        self.server_map = {
            'reports_': self.ni43101_reports_server,
            'insiders_': self.insiders_server,
            'people_': self.people_server,
            'company_dossier': self.socrates_server,
            'screen_companies': self.socrates_server,
            'news_search': self.socrates_server,
            'news_read_release': self.socrates_server,
            'documents_search': self.socrates_server,
            'documents_list': self.socrates_server,
            'industry_news': self.socrates_server,
            'insights_': self.insights_server,
            'mining_': self.mining_server,
            'financial_': self.financial_server,
            'alphavantage_': self.alpha_vantage_server,
            'document_': self.document_processor,
            'search_': self.document_search,
            'get_document_': self.document_search,
            'get_latest_news': self.news_release_server,
            'search_news_releases': self.news_release_server,
            'get_news_by': self.news_release_server,
            'get_recent_news_all': self.news_release_server,
            'search_news_all': self.news_release_server,
            'process_company_news': self.news_content_processor,
            'search_news_content': self.news_content_processor,
            'get_news_context': self.news_content_processor,
        }

    def _get_all_tools(self) -> List[Dict]:
        """Get tool definitions from all MCP servers"""
        tools = []
        tools.extend(self.mining_server.get_tool_definitions())
        tools.extend(self.financial_server.get_tool_definitions())
        tools.extend(self.alpha_vantage_server.get_tool_definitions())
        tools.extend(self.document_processor.get_tool_definitions())
        tools.extend(self.document_search.get_tools())
        tools.extend(self.news_release_server.get_tool_definitions())
        tools.extend(self.news_content_processor.get_tool_definitions())
        tools.extend(self.ni43101_reports_server.get_tool_definitions())
        tools.extend(self.insiders_server.get_tool_definitions())
        tools.extend(self.people_server.get_tool_definitions())
        tools.extend(self.socrates_server.get_tool_definitions())
        tools.extend(self.insights_server.get_tool_definitions())
        # Same gate as the optimized client: only tools the chat registry
        # registers. This list used to be every server's full set, so any
        # request with "optimized": false could have the model run Docling
        # on the web worker (document_process_*) or fetch and index arbitrary
        # URLs (process_company_news).
        registry = get_registry()
        return [t for t in tools if registry.is_chat_tool(t.get('name'))]

    def _route_tool_call(self, tool_name: str, parameters: Dict) -> Any:
        """Route tool call to appropriate MCP server.

        Most-specific (longest) prefix wins. Insertion-order matching sent
        search_news_releases / search_news_all / search_news_content to the
        'search_' entry (DocumentSearchServer), which answers them all with
        "Unknown tool" — the exact drift bug client_optimized fixed, but this
        legacy client still serves the non-optimized path.
        """
        if not get_registry().is_chat_tool(tool_name):
            return {'error': f'Tool not available in chat: {tool_name}'}

        for prefix in sorted(self.server_map, key=len, reverse=True):
            if tool_name.startswith(prefix):
                result = self.server_map[prefix].execute_tool(tool_name, parameters)
                # The same tier rules as the optimized client.
                from core.entitlements import resolve_effective_tier
                from mcp_servers.tool_gates import gate_tool_result
                return gate_tool_result(tool_name, result, resolve_effective_tier(self.user))

        return {'error': f'No server found for tool: {tool_name}'}

    def chat(self, message: str, conversation_history: List[Dict] = None,
             system_prompt: str = None, max_tokens: int = 2000) -> Dict:
        """
        Send a message to Claude with tool access.

        Args:
            message: User's message
            conversation_history: Previous messages in conversation
            system_prompt: System prompt (optional)
            max_tokens: Maximum tokens in response

        Returns:
            Dict with 'message', 'tool_calls', and 'usage'
        """

        if conversation_history is None:
            conversation_history = []

        # Default system prompt
        if system_prompt is None:
            today = datetime.now().strftime('%B %d, %Y')
            system_prompt = f"""You are an AI assistant for a junior gold mining investment platform.

Today's date is {today}. All dates in the database are real and current — do NOT treat any dates as test data or futuristic.

You have access to a comprehensive database of mining companies, projects, resources, financial data, and market information.
Use the available tools to answer questions accurately about:

MINING DATA:
- Mining companies and their details
- Mining projects (location, stage, commodity, ownership)
- Resource estimates (gold, silver, copper)
- Economic studies and project economics (NPV, IRR, capex, opex)

FINANCIAL DATA:
- Stock prices and market capitalization
- Trading volume and shares outstanding
- Capital raises and financings (private placements, offerings)
- Investor information and ownership
- Market comparisons and valuations
- Financing trends and analytics

MARKET DATA:
- Stored daily prices, volume and market cap via financial_get_market_data
- There are no live quotes; give the latest stored close and its date

DOCUMENT SEARCH (Semantic Search with RAG):
- Search across all processed NI 43-101 reports and technical documents
- Ask detailed questions about drilling results, metallurgy, geology, infrastructure
- Get specific information with document citations
- Use search_documents for any detailed questions about technical reports
- Use get_document_context to get formatted context for answering questions

NEWS RELEASES & PRESS RELEASES:
- Access to company news releases and press releases
- Get the latest news releases for any mining company
- Search news releases by keywords or date range
- News releases include titles, dates, URLs, and types
- Use get_latest_news_releases to get recent news for a company
- Use search_news_releases to find news by specific topics or keywords
- Use get_recent_news_all_companies to see which companies have published news recently (this week, today, etc.) - does NOT require a company name

NEWS CONTENT SEARCH (Semantic Search with RAG):
- Search across all processed news content using semantic search
- News releases, articles, and company news are chunked and embedded for accurate retrieval
- Use search_news_content to find relevant news by meaning, not just keywords
- Use get_news_context to get formatted news context for answering questions
- Combines with document search to provide comprehensive answers from all sources

When presenting data:
- Format numbers clearly (use commas for thousands, appropriate decimals)
- Use $ for currency values, M for millions (e.g., $5.2M)
- Provide context (dates, sources, categories)
- Explain technical terms if needed (like M&I, PEA, NI 43-101, market cap, NPV)
- Be concise but thorough
- If you use a tool, explain what data you found
- For financial data, always note the date of the information
- When answering from document search, cite the source document

If you don't have access to specific information, say so clearly and suggest where the user might find it."""

        # Build messages list
        messages = conversation_history + [
            {"role": "user", "content": message}
        ]

        # Get available tools
        tools = self._get_all_tools()

        # Initial API call
        # extra_body: top-level automatic prompt caching (anthropic 0.75.0 has
        # no typed cache_control param, so it must go through the raw body)
        response = self.client.messages.create(
            model=ASSISTANT_MODEL,
            max_tokens=max_tokens,
            system=system_prompt,
            tools=tools,
            messages=messages,
            extra_body={"cache_control": {"type": "ephemeral"}}
        )

        # Track all tool calls made
        all_tool_calls = []

        # Handle tool calling loop. Bounded: an uncapped loop with a tool
        # that keeps erroring pinned a gunicorn worker indefinitely (the
        # optimized client added the same cap for the same reason).
        MAX_TOOL_ROUNDS = 15
        tool_rounds = 0

        while response.stop_reason == "tool_use" and tool_rounds < MAX_TOOL_ROUNDS:
            tool_rounds += 1

            # Extract tool calls from response
            tool_results = []
            for content_block in response.content:
                if content_block.type == "tool_use":
                    tool_name = content_block.name
                    tool_input = content_block.input

                    # Execute tool via MCP server
                    result = self._route_tool_call(tool_name, tool_input)

                    # Track this tool call
                    all_tool_calls.append({
                        'tool': tool_name,
                        'input': tool_input,
                        'result': result
                    })

                    # Format result for Claude
                    from .client_optimized import serialize_tool_result
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": content_block.id,
                        "content": serialize_tool_result(result)
                    })

            # Continue conversation with tool results
            messages.extend([
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": tool_results}
            ])

            response = self.client.messages.create(
                model=ASSISTANT_MODEL,
                max_tokens=max_tokens,
                system=system_prompt,
                tools=tools,
                messages=messages,
                extra_body={"cache_control": {"type": "ephemeral"}}
            )

        # Extract final text response
        final_message = ""
        for content_block in response.content:
            if hasattr(content_block, "text"):
                final_message += content_block.text

        return {
            'message': final_message,
            'tool_calls': all_tool_calls,
            'usage': {
                'input_tokens': response.usage.input_tokens,
                'output_tokens': response.usage.output_tokens
            },
            'conversation_history': messages + [
                {"role": "assistant", "content": response.content}
            ]
        }
