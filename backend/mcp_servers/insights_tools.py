"""
Insights Tools MCP Server
=========================

Analytics tools that turn the platform's historical data into investor-facing
insight. Every tool here is callable by the AI assistant.

Tools in this module
--------------------
1.  insights_compare_stock_performance - rank % price moves across companies
2.  insights_catalyst_impact           - event study: how news moves a stock
6.  insights_project_due_diligence     - RAG Q&A across a company's reports
7.  insights_resource_growth           - resource-estimate evolution over time
8.  insights_economic_rerate           - re-rate a PEA/FS at today's gold price
11. insights_daily_briefing            - per-watchlist digest of recent activity

(Tool numbers match the product-planning list; #3/#4/#5/#10 land in a later
batch, #9 was dropped by request.)

Design notes
------------
* All DB access is parameterized Django ORM.
* Companies are soft-deletable; every query filters ``is_deleted=False``.
* Decimals are converted to float for JSON-safe tool results.
* Metal-price tools cover precious metals only (gold/silver/platinum/
  palladium) - base-metal price history does not yet exist on the platform.
"""

import logging
import statistics
from datetime import timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.db.models import Q
from django.utils import timezone

from .base import BaseMCPServer

logger = logging.getLogger(__name__)

# Resource categories that can be summed without double-counting. 'mni'
# (Measured & Indicated combined) and reserve categories overlap these, so
# they are reported separately rather than added in.
ADDITIVE_RESOURCE_CATEGORIES = ['inferred', 'indicated', 'measured']
RESERVE_CATEGORIES = ['proven', 'probable']

# The watchlist briefing's daily closes: at most this many per company, and
# about this many across the watchlist (a long list gets fewer each, three
# at least), so the result stays a few thousand tokens whatever its size.
BRIEFING_CLOSES_PER_COMPANY = 10
BRIEFING_CLOSES_TOTAL = 150


def _whole(params: Dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    """A whole-number parameter kept between `low` and `high`. The model now
    and then sends null, '' or words ("90 days"): int() of those raised and
    the reader got an error where the default would have answered."""
    raw = params.get(key)
    try:
        value = int(float(raw)) if raw not in (None, '') else default
    except (TypeError, ValueError, OverflowError):
        value = default
    return max(low, min(value, high))


def _f(value) -> Optional[float]:
    """Convert a Decimal/number to float for JSON output; pass through None."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return value


def _pct(part: float, whole: float) -> Optional[float]:
    """Percentage change helper, guarding division by zero."""
    if not whole:
        return None
    return round((part - whole) / whole * 100, 2)


class InsightsToolsServer(BaseMCPServer):
    """MCP server exposing historical-data analytics tools."""

    def __init__(self, company_id: int = None, user=None):
        super().__init__(company_id=company_id, user=user)
        self._rag_manager = None  # lazily built - heavy (ChromaDB + embeddings)

    def _register_tools(self):
        """Required by BaseMCPServer; schemas are returned via get_tool_definitions()."""
        pass

    # ------------------------------------------------------------------ #
    # Shared helpers
    # ------------------------------------------------------------------ #

    @property
    def rag_manager(self):
        if self._rag_manager is None:
            from .rag_utils import get_rag_manager
            self._rag_manager = get_rag_manager()
        return self._rag_manager

    @staticmethod
    def _ticker_display(company) -> str:
        ticker = (company.ticker_symbol or "").strip()
        exchange = (company.exchange or "").upper()
        if not ticker:
            return company.name
        # Some tickers already carry an exchange suffix (e.g. 'ABA.V') - don't
        # double it up into 'ABA.V.TSXV'.
        if "." in ticker:
            return ticker
        return f"{ticker}.{exchange}" if exchange else ticker

    @staticmethod
    def _commodity_map(company_ids) -> Dict[int, str]:
        """
        Map company_id -> primary commodity in one query. The flagship
        project's commodity is preferred; otherwise the first project's.
        """
        from core.models import Project

        result: Dict[int, str] = {}
        projects = Project.objects.filter(
            company_id__in=list(company_ids)
        ).order_by("company_id", "-is_flagship")
        for p in projects:
            result.setdefault(p.company_id, p.primary_commodity)
        return result

    # ------------------------------------------------------------------ #
    # Tool definitions
    # ------------------------------------------------------------------ #

    def get_tool_definitions(self) -> List[Dict]:
        return [
            {
                "name": "insights_compare_stock_performance",
                "description": (
                    "Compare share-price performance of 2-10 mining companies "
                    "over a chosen window. Returns each company's % price change, "
                    "daily volatility, and a best-to-worst ranking. Use when the "
                    "user wants to compare how companies' stocks have done, or "
                    "the % move of one or more stocks over a period."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "companies": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "2-10 company names or tickers to compare "
                                "(e.g. ['Aston Bay', 'GROY', '1911 Gold'])."
                            ),
                        },
                        "days": {
                            "type": "integer",
                            "description": "Look-back window in calendar days (default 90, max 400).",
                            "default": 90,
                        },
                    },
                    "required": ["companies"],
                },
            },
            {
                "name": "insights_catalyst_impact",
                "description": (
                    "Event study for one company: measures how its share price "
                    "historically reacted to each TYPE of news (drill results, "
                    "resource updates, financings, etc.) at 1, 5 and 20 trading "
                    "days after the release. Reveals which catalysts actually "
                    "move the stock. Use when the user asks whether a company's "
                    "news moves its price, or which news matters."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {
                            "type": "string",
                            "description": "Company name or ticker.",
                        },
                        "days_back": {
                            "type": "integer",
                            "description": "How far back to include news events (default 365).",
                            "default": 365,
                        },
                    },
                    "required": ["company_name"],
                },
            },
            {
                "name": "insights_project_due_diligence",
                "description": (
                    "Answer a due-diligence question about a company by semantic "
                    "search across its processed NI 43-101 technical reports and "
                    "documents (RAG). Returns relevant report passages with "
                    "citations to synthesize an answer. Use for technical "
                    "questions: metallurgy, infrastructure, permitting, "
                    "geology, qualified-person statements, project risks."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {
                            "type": "string",
                            "description": "Company whose reports to search.",
                        },
                        "question": {
                            "type": "string",
                            "description": "The due-diligence question to answer.",
                        },
                        "max_sections": {
                            "type": "integer",
                            "description": "Number of report passages to return (default 6, max 15).",
                            "default": 6,
                        },
                    },
                    "required": ["company_name", "question"],
                },
            },
            {
                "name": "insights_resource_growth",
                "description": (
                    "Track how a company's mineral resource estimates have "
                    "evolved across successive NI 43-101 reports - contained "
                    "ounces, grade, and tonnage by category over time. Use when "
                    "the user asks whether a project's resource is growing, or "
                    "wants the resource history of a company/project."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {
                            "type": "string",
                            "description": "Company name or ticker.",
                        },
                        "project_name": {
                            "type": "string",
                            "description": "Optional. Restrict to one project of the company.",
                        },
                    },
                    "required": ["company_name"],
                },
            },
            {
                "name": "insights_economic_rerate",
                "description": (
                    "Re-rate a project's economic study (PEA/PFS/FS) at today's "
                    "gold price. Economic studies bake in a gold-price assumption; "
                    "this tool compares it to the live gold price and estimates "
                    "the revalued NPV and lifetime cash-flow uplift. GOLD "
                    "projects only. Use when the user asks what a project is "
                    "worth at the current gold price, or how stale a study is."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {
                            "type": "string",
                            "description": "Company name or ticker.",
                        },
                        "project_name": {
                            "type": "string",
                            "description": "Optional. Restrict to one project of the company.",
                        },
                        "current_gold_price": {
                            "type": "number",
                            "description": (
                                "Optional override for the current gold price "
                                "(USD/oz). If omitted, the latest stored price "
                                "is used."
                            ),
                        },
                    },
                    "required": ["company_name"],
                },
            },
            {
                "name": "insights_daily_briefing",
                "description": (
                    "Generate a digest of recent activity across the current "
                    "user's watchlist: each company's price move in the last "
                    "completed trading session and over the window, with the "
                    "daily closes behind it, news "
                    "releases, new financings and newly added documents. Use when "
                    "the user asks for a briefing, a watchlist summary, or "
                    "'what happened with my companies'. Requires a logged-in user."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "watchlist_name": {
                            "type": "string",
                            "description": (
                                "Optional. Which watchlist to summarize; "
                                "defaults to the user's default watchlist."
                            ),
                        },
                        "days_back": {
                            "type": "integer",
                            "description": "Activity window in days (default 7, max 60).",
                            "default": 7,
                        },
                    },
                    "required": [],
                },
            },
            {
                "name": "insights_unusual_activity",
                "description": (
                    "Detect days when a company's trading volume spiked far "
                    "above its recent average, and cross-reference news to "
                    "label each spike explained or unexplained. Use when the "
                    "user asks about unusual volume, abnormal trading, or "
                    "possible accumulation in a stock."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {
                            "type": "string",
                            "description": "Company name or ticker.",
                        },
                        "days_back": {
                            "type": "integer",
                            "description": "Window of days to scan (default 90, max 365).",
                            "default": 90,
                        },
                        "volume_multiple": {
                            "type": "number",
                            "description": (
                                "Flag days with volume >= this multiple of the "
                                "trailing 20-day average (default 2.5)."
                            ),
                            "default": 2.5,
                        },
                    },
                    "required": ["company_name"],
                },
            },
            {
                "name": "insights_dilution_history",
                "description": (
                    "Show a company's share-dilution history from its financing "
                    "record: shares issued per raise, cumulative issuance versus "
                    "current shares outstanding, and outstanding warrant "
                    "tranches. Use when the user asks how much a company has "
                    "diluted shareholders or about warrant overhang."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {
                            "type": "string",
                            "description": "Company name or ticker.",
                        },
                    },
                    "required": ["company_name"],
                },
            },
            {
                "name": "insights_capital_flow",
                "description": (
                    "Aggregate sector-wide financing activity into monthly "
                    "trends - total capital raised, deal count, average raise "
                    "size, and breakdowns by financing type and commodity. Use "
                    "when the user asks about sector capital raising, financing "
                    "trends, or where investor money is flowing."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "days_back": {
                            "type": "integer",
                            "description": "Look-back window in days (default 365, max 1095).",
                            "default": 365,
                        },
                        "commodity": {
                            "type": "string",
                            "description": (
                                "Optional. Restrict to companies whose primary "
                                "commodity matches (e.g. 'gold', 'silver')."
                            ),
                        },
                    },
                    "required": [],
                },
            },
            {
                "name": "insights_peer_valuation",
                "description": (
                    "Rank companies by market capitalization per contained "
                    "resource ounce ('ounces in the ground' valuation) to find "
                    "cheap and expensive peers. Filterable by commodity and "
                    "country. Use when the user asks which companies look cheap "
                    "or undervalued relative to their gold resources."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "commodity": {
                            "type": "string",
                            "description": "Optional. Primary-commodity filter (e.g. 'gold').",
                        },
                        "country": {
                            "type": "string",
                            "description": "Optional. Project-country filter.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Max companies to return (default 25, max 100).",
                            "default": 25,
                        },
                    },
                    "required": [],
                },
            },
            {
                "name": "insights_liquidity",
                "description": (
                    "How tradeable juniors' stocks are, as the site's Liquidity Screener "
                    "measures it: median daily dollar volume over the last 60 traded "
                    "sessions, the band (untradeable under $1K, very thin under $5K, thin "
                    "under $25K, moderate under $100K, liquid above), and the days to exit "
                    "a position at 20% of a session's volume. One call ranks every company: "
                    "use it for 'most / least liquid juniors', 'how long to sell a $X "
                    "position in Y', liquidity of one company."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "company_name": {"type": "string",
                                         "description": "Optional: one company (name or ticker)."},
                        "order": {"type": "string", "enum": ["most_liquid", "least_liquid"],
                                  "description": "Ranking order (default most_liquid)."},
                        "band": {"type": "string",
                                 "enum": ["untradeable", "very_thin", "thin", "moderate", "liquid"],
                                 "description": "Optional: only companies in this band."},
                        "exchange": {"type": "string", "description": "Optional: 'tsx', 'tsxv' or 'cse'."},
                        "position": {"type": "number",
                                     "description": "Position size for days-to-exit, in the trading currency (default 25000)."},
                        "limit": {"type": "integer", "description": "Rows to return (default 20, max 50)."},
                    },
                    "required": [],
                },
            },
        ]

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #

    def execute_tool(self, tool_name: str, parameters: Dict) -> Dict:
        handlers = {
            "insights_compare_stock_performance": self._compare_stock_performance,
            "insights_catalyst_impact": self._catalyst_impact,
            "insights_project_due_diligence": self._project_due_diligence,
            "insights_resource_growth": self._resource_growth,
            "insights_economic_rerate": self._economic_rerate,
            "insights_daily_briefing": self._daily_briefing,
            "insights_unusual_activity": self._unusual_activity,
            "insights_dilution_history": self._dilution_history,
            "insights_capital_flow": self._capital_flow,
            "insights_peer_valuation": self._peer_valuation,
            "insights_liquidity": self._liquidity,
        }
        handler = handlers.get(tool_name)
        if handler is None:
            return {"error": f"Unknown tool: {tool_name}"}
        try:
            return handler(parameters or {})
        except ValueError as e:
            return {"error": str(e)}
        except Exception as e:
            logger.error("InsightsToolsServer.%s failed: %s", tool_name, e, exc_info=True)
            return {"error": f"Tool '{tool_name}' failed: {e}"}

    handle_tool_call = execute_tool

    # ------------------------------------------------------------------ #
    # Tool 1: Stock performance comparison
    # ------------------------------------------------------------------ #

    def _compare_stock_performance(self, params: Dict) -> Dict:
        # Every company over the same span, the briefing's (core/briefing_prices):
        # from the last close on or before `session - days` to the last close on
        # or before the session. Until 2026-11-28 each was measured from its own
        # first stored close inside the window, so one ranking mixed spans, and
        # weekend-stamped rows counted.
        from core.briefing_prices import (
            add_carried_bases, closes_by_company, index_session, move_pct, read_window,
            session_date, window_closes,
        )
        from core.trading_calendar import today_et

        companies = params.get("companies") or []
        if not isinstance(companies, list) or len(companies) < 1:
            return {"error": "Provide a 'companies' list with at least one name/ticker."}
        if len(companies) > 10:
            return {"error": "Compare at most 10 companies at once."}
        days = _whole(params, "days", 90, 7, 400)

        resolved = []
        unresolved = []
        for ident in companies:
            company = self._resolve_company(ident)
            if company is None:
                unresolved.append(ident)
            elif all(c.id != company.id for c in resolved):
                resolved.append(company)

        closes = closes_by_company([c.id for c in resolved], today_et(), days)
        session = session_date(closes, today_et(), index_session())
        add_carried_bases(closes, session, days)

        results = []
        for company in resolved:
            rows = closes.get(company.id, [])
            window = read_window(rows, session, days)
            if window is None or window.base is None:
                results.append({
                    "company": company.name,
                    "company_id": company.id,
                    "ticker": self._ticker_display(company),
                    "error": "Not enough price history in this window.",
                    "data_points": len(rows),
                })
                continue

            series = window_closes(rows, window, 1000)
            # Daily % returns for volatility, between consecutive closes on file.
            returns = [s["change_pct"] / 100 for s in series if s.get("change_pct") is not None]
            volatility = (
                round(statistics.pstdev(returns) * 100, 2) if len(returns) >= 2 else None
            )
            start_price = _f(window.base.close_price)
            end_price = _f(window.latest.close_price)
            change = move_pct(window.latest.close_price, window.base.close_price)

            results.append({
                "company": company.name,
                # For the answer's Stock Comparator link (socrates._preset_rows),
                # which otherwise looks each company up by name.
                "company_id": company.id,
                "ticker": self._ticker_display(company),
                "currency": window.latest.currency,
                "start_date": window.base.date.isoformat(),
                "start_price": start_price,
                "end_date": window.latest.date.isoformat(),
                "end_price": end_price,
                "pct_change": change,
                "daily_volatility_pct": volatility,
                "data_points": len(series),
                **({} if change is not None or start_price is None else {
                    "note": "The move is outside the feed's 5x band: a feed error or an unrestated "
                            "consolidation, so no change is given."}),
            })

        ranked = sorted(
            [r for r in results if r.get("pct_change") is not None],
            key=lambda r: r["pct_change"],
            reverse=True,
        )

        return {
            "window_days": days,
            # One span for every company: the close on or before this day
            # to the close on or before the session.
            "session": session.isoformat() if session else None,
            "window_start": (session - timedelta(days=days)).isoformat() if session else None,
            "companies_compared": len(ranked),
            "ranking_best_to_worst": [r["ticker"] for r in ranked],
            "best_performer": ranked[0] if ranked else None,
            "worst_performer": ranked[-1] if ranked else None,
            "results": results,
            "unresolved_inputs": unresolved,
        }

    # ------------------------------------------------------------------ #
    # Tool 2: Catalyst impact (event study)
    # ------------------------------------------------------------------ #

    def _catalyst_impact(self, params: Dict) -> Dict:
        from core.models import NewsRelease, StockPrice

        company = self._resolve_company(params.get("company_name"))
        if company is None:
            return {"error": f"Company '{params.get('company_name')}' not found."}
        days_back = _whole(params, "days_back", 365, 30, 1095)

        # Full price history as an ordered list so we can step trading days.
        prices = list(
            StockPrice.objects.filter(company=company).order_by("date")
        )
        if len(prices) < 22:
            return {
                "company": company.name,
                "found": False,
                "message": "Not enough price history for an event study (need 20+ trading days).",
            }
        price_dates = [p.date for p in prices]

        cutoff = timezone.localdate() - timedelta(days=days_back)
        events = NewsRelease.objects.filter(
            company=company, release_date__gte=cutoff
        ).order_by("release_date")

        horizons = {"1d": 1, "5d": 5, "20d": 20}
        # by_type[release_type][horizon] -> list of % reactions
        by_type: Dict[str, Dict[str, List[float]]] = {}
        analyzed = 0

        first_price_date = price_dates[0]
        for ev in events:
            # Skip events that predate the price history - anchoring them to
            # the first available day would yield a spurious, identical
            # "reaction" for every such event.
            if ev.release_date < first_price_date:
                continue
            # First trading day on/after the release date.
            idx = next(
                (i for i, d in enumerate(price_dates) if d >= ev.release_date), None
            )
            if idx is None:
                continue
            base = float(prices[idx].close_price or 0)
            if base <= 0:
                continue

            analyzed += 1
            bucket = by_type.setdefault(
                ev.release_type, {h: [] for h in horizons}
            )
            for label, offset in horizons.items():
                tgt = idx + offset
                if tgt < len(prices) and prices[tgt].close_price:
                    reaction = (float(prices[tgt].close_price) - base) / base * 100
                    bucket[label].append(round(reaction, 2))

        if analyzed == 0:
            return {
                "company": company.name,
                "found": False,
                "message": f"No news releases found in the last {days_back} days.",
            }

        type_display = dict(NewsRelease.RELEASE_TYPES)
        summary = []
        for rtype, horizon_data in by_type.items():
            entry = {
                "release_type": type_display.get(rtype, rtype),
                "event_count": len(horizon_data["1d"]) or len(horizon_data["5d"]),
            }
            for label in horizons:
                values = horizon_data[label]
                entry[f"avg_change_{label}"] = (
                    round(statistics.mean(values), 2) if values else None
                )
                entry[f"sample_{label}"] = len(values)
            summary.append(entry)

        summary.sort(key=lambda e: e["event_count"], reverse=True)

        return {
            "company": company.name,
            "ticker": self._ticker_display(company),
            "found": True,
            "window_days": days_back,
            "total_events_analyzed": analyzed,
            "by_catalyst_type": summary,
            "note": (
                "Average % share-price change measured at 1/5/20 trading days "
                "after each release. Small samples (sample_* < 4) are weak "
                "evidence - treat as directional only."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 6: Project due-diligence (RAG)
    # ------------------------------------------------------------------ #

    def _project_due_diligence(self, params: Dict) -> Dict:
        company = self._resolve_company(params.get("company_name"))
        if company is None:
            return {"error": f"Company '{params.get('company_name')}' not found."}
        question = (params.get("question") or "").strip()
        if not question:
            return {"error": "A 'question' is required."}
        max_sections = _whole(params, "max_sections", 6, 1, 15)

        results = self.rag_manager.search_documents(
            query=question, n_results=max_sections, filter_company=company.name
        )
        if not results:
            return {
                "company": company.name,
                "question": question,
                "found": False,
                "message": (
                    f"No processed report content found for {company.name}. "
                    "The company may not have any NI 43-101 reports ingested yet."
                ),
            }

        sections = []
        documents_seen = {}
        for idx, r in enumerate(results, 1):
            meta = r.get("metadata", {}) or {}
            doc_id = meta.get("document_id")
            title = meta.get("document_title", "Unknown report")
            documents_seen.setdefault(doc_id, title)
            sections.append({
                "rank": idx,
                "text": r.get("text", ""),
                "source": {
                    "document_id": doc_id,
                    "document_title": title,
                    "document_date": meta.get("document_date"),
                    "document_type": meta.get("document_type"),
                },
            })

        return {
            "company": company.name,
            "question": question,
            "found": True,
            "sections": sections,
            "source_documents": [
                {"document_id": k, "title": v} for k, v in documents_seen.items()
            ],
            "hint": (
                "Synthesize an answer from these passages and cite the document "
                "title and date for each claim. State clearly if the passages do "
                "not fully answer the question."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 7: Resource growth over time
    # ------------------------------------------------------------------ #

    def _resource_growth(self, params: Dict) -> Dict:
        from core.models import Project, ResourceEstimate

        company = self._resolve_company(params.get("company_name"))
        if company is None:
            return {"error": f"Company '{params.get('company_name')}' not found."}

        projects = Project.objects.filter(company=company)
        project_name = (params.get("project_name") or "").strip()
        if project_name:
            projects = projects.filter(name__icontains=project_name)
        projects = list(projects)
        if not projects:
            return {
                "company": company.name,
                "found": False,
                "message": "No matching projects found for this company.",
            }

        category_display = dict(ResourceEstimate.RESOURCE_CATEGORIES)
        project_reports = []

        for project in projects:
            estimates = ResourceEstimate.objects.filter(project=project).order_by(
                "report_date"
            )
            # Group estimate rows by report_date (one report can list several
            # categories).
            by_date: Dict[str, List[ResourceEstimate]] = {}
            for est in estimates:
                by_date.setdefault(est.report_date.isoformat(), []).append(est)
            if not by_date:
                continue

            timeline = []
            for report_date, rows in sorted(by_date.items()):
                categories = []
                additive_gold = 0.0
                reserve_gold = 0.0
                for r in rows:
                    gold_oz = _f(r.gold_ounces) or 0.0
                    if r.category in ADDITIVE_RESOURCE_CATEGORIES:
                        additive_gold += gold_oz
                    elif r.category in RESERVE_CATEGORIES:
                        reserve_gold += gold_oz
                    categories.append({
                        "category": category_display.get(r.category, r.category),
                        "tonnes": _f(r.tonnes),
                        "gold_grade_gpt": _f(r.gold_grade_gpt),
                        "gold_ounces": _f(r.gold_ounces),
                        "silver_ounces": _f(r.silver_ounces),
                    })
                timeline.append({
                    "report_date": report_date,
                    "standard": rows[0].get_standard_display(),
                    "categories": categories,
                    "resource_gold_oz_excl_reserves": round(additive_gold, 0) or None,
                    "reserve_gold_oz": round(reserve_gold, 0) or None,
                })

            growth = None
            if len(timeline) >= 2:
                first, last = timeline[0], timeline[-1]
                f_oz = first["resource_gold_oz_excl_reserves"]
                l_oz = last["resource_gold_oz_excl_reserves"]
                if f_oz and l_oz:
                    growth = {
                        "first_report": first["report_date"],
                        "latest_report": last["report_date"],
                        "first_resource_gold_oz": f_oz,
                        "latest_resource_gold_oz": l_oz,
                        "change_pct": _pct(l_oz, f_oz),
                    }

            project_reports.append({
                "project": project.name,
                "primary_commodity": project.primary_commodity,
                "estimate_count": len(timeline),
                "timeline": timeline,
                "growth_summary": growth,
            })

        if not project_reports:
            return {
                "company": company.name,
                "found": False,
                "message": "No resource estimates are on record for this company.",
            }

        return {
            "company": company.name,
            "company_id": company.id,
            "found": True,
            "projects": project_reports,
            "note": (
                "'resource_gold_oz_excl_reserves' sums Inferred + Indicated + "
                "Measured only. Measured & Indicated (combined) and reserve "
                "categories are listed separately to avoid double-counting."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 8: Economic study re-rate at today's gold price
    # ------------------------------------------------------------------ #

    def _economic_rerate(self, params: Dict) -> Dict:
        from core.models import EconomicStudy, MetalPrice, Project

        company = self._resolve_company(params.get("company_name"))
        if company is None:
            return {"error": f"Company '{params.get('company_name')}' not found."}

        # Current gold price: explicit override, else latest stored XAU price.
        current_price = params.get("current_gold_price")
        price_source = "user-provided"
        if current_price is None:
            latest = MetalPrice.get_latest_prices().get("XAU")
            if latest is None:
                return {
                    "error": "No stored gold price available; pass current_gold_price."
                }
            current_price = float(latest.mid_price)
            price_source = f"stored Kitco price ({latest.scraped_at.date().isoformat()})"
        current_price = float(current_price)

        projects = Project.objects.filter(company=company)
        project_name = (params.get("project_name") or "").strip()
        if project_name:
            projects = projects.filter(name__icontains=project_name)

        studies = EconomicStudy.objects.filter(project__in=projects).select_related(
            "project"
        ).order_by("-release_date")
        if not studies:
            return {
                "company": company.name,
                "found": False,
                "message": "No economic studies (PEA/PFS/FS) on record for this company.",
            }

        rerated = []
        for study in studies:
            entry = {
                "project": study.project.name,
                "study_type": study.get_study_type_display(),
                "release_date": study.release_date.isoformat(),
                # In the study's own reporting currency: `npv_5_usd` holds the
                # figure as the report states it, and four studies on file
                # state it in C$ (Snowline's Rogue C$3,367M was handed over as
                # "US$3.37 billion", 2026-11-27). No rate is stored to convert.
                "original_npv_5pct_m": _f(study.npv_5_usd),
                # The study's recorded currency since 2026-11-29; blank on
                # studies not yet placed.
                "npv_currency": {"CAD": "C$ (Canadian dollars), as the study states it",
                                 "USD": "US$, as the study states it"}.get(
                    getattr(study, "currency", ""),
                    "as stated in the study (not recorded: usually US$; some Canadian studies report C$)"),
                "original_irr_pct": _f(study.irr_percent),
                "gold_price_assumption": _f(study.gold_price_assumption),
                "aisc_per_oz": _f(study.aisc_per_oz),
                "annual_production_oz": study.annual_production_oz,
                "mine_life_years": _f(study.mine_life_years),
                "current_gold_price": round(current_price, 2),
            }

            assumed = _f(study.gold_price_assumption)
            aisc = _f(study.aisc_per_oz)

            if not assumed:
                entry["rerate"] = None
                entry["rerate_note"] = "Study has no gold-price assumption on record."
                rerated.append(entry)
                continue

            entry["price_delta_per_oz"] = round(current_price - assumed, 2)
            # Today's price against the assumption, named by its direction: as
            # a bare "price_change_pct" of 69.77 an answer called a US$2,150
            # assumption "69.7% below" a US$3,650 spot (2026-11-27).
            spot_vs = _pct(current_price, assumed)
            entry["spot_vs_assumption_pct"] = spot_vs
            if spot_vs is not None:
                entry["spot_vs_assumption"] = (
                    f"Today's gold price (US${current_price:,.0f}/oz) is "
                    f"{abs(spot_vs):.1f}% {'above' if spot_vs >= 0 else 'below'} the study's "
                    f"US${assumed:,.0f}/oz assumption; the assumption is "
                    f"{abs(_pct(assumed, current_price)):.1f}% "
                    f"{'below' if spot_vs >= 0 else 'above'} today's price."
                )

            # Lifetime undiscounted pre-tax cash-flow swing from the price move.
            if study.annual_production_oz and study.mine_life_years:
                lifetime_oz = study.annual_production_oz * float(study.mine_life_years)
                entry["lifetime_pretax_delta_usd_m"] = round(
                    lifetime_oz * (current_price - assumed) / 1_000_000, 1
                )

            # Margin-leverage NPV re-rate (rule of thumb): NPV scales roughly
            # with operating margin per ounce when the cost base is fixed.
            if aisc is not None and study.npv_5_usd is not None:
                margin_old = assumed - aisc
                margin_new = current_price - aisc
                if margin_old > 0:
                    leverage = margin_new / margin_old
                    entry["margin_leverage_factor"] = round(leverage, 2)
                    entry["rerated_npv_estimate_m"] = round(
                        _f(study.npv_5_usd) * leverage, 1
                    )
                else:
                    entry["rerate_note"] = (
                        "Original margin (assumed price - AISC) is non-positive; "
                        "leverage re-rate not meaningful."
                    )
            else:
                entry["rerate_note"] = (
                    "Missing AISC or original NPV; only the lifetime cash-flow "
                    "delta could be estimated."
                )

            rerated.append(entry)

        return {
            "company": company.name,
            "found": True,
            "current_gold_price_used": round(current_price, 2),
            "price_source": price_source,
            "studies": rerated,
            "methodology": (
                "NPV figures ('original_npv_5pct_m', 'rerated_npv_estimate_m') are "
                "in millions of the study's own reporting currency, as the report "
                "states it: name the currency from the report (US$ or C$), never "
                "assume US$. Re-rate is an approximation. 'rerated_npv_estimate' scales the "
                "original NPV by the change in operating margin per ounce "
                "(margin = gold price - AISC) - a standard rule of thumb, NOT a "
                "rebuilt cash-flow model. It ignores taxes, royalties, "
                "sustaining-capital changes and grade/recovery effects. Treat "
                "as indicative."
            ),
        }

    def _liquidity(self, params: Dict) -> Dict:
        """The Liquidity Screener's own computation (core.views.market_quality.
        liquidity_data), ranked or filtered here so one call answers a ranking
        (2026-11-28: the chip had no tool and became a how-it-works question)."""
        from core.views.market_quality import PARTICIPATION_RATE, liquidity_data

        try:
            position = float(params.get("position") or 25_000)
        except (TypeError, ValueError):
            position = 25_000.0
        position = min(max(position, 100.0), 100_000_000.0)
        try:
            limit = max(1, min(int(params.get("limit") or 20), 50))
        except (TypeError, ValueError):
            limit = 20
        band = (params.get("band") or "").strip()
        data = liquidity_data(position, PARTICIPATION_RATE, band)
        rows = data["results"]
        exchange = (params.get("exchange") or "").strip().lower()
        if exchange:
            rows = [r for r in rows if (r.get("exchange") or "").lower() == exchange]
        out = {"position_size": position, "participation_rate": PARTICIPATION_RATE,
               "method": data["assumptions"]["method"], "currency": data["assumptions"]["currency"],
               "companies_measured": data["count"], "distribution": data["distribution"]}
        if params.get("company_name"):
            company = self._resolve_company(params.get("company_name"))
            if company is None:
                return {"error": f"Company '{params.get('company_name')}' not found."}
            ranked = sorted(data["results"], key=lambda r: -r["median_daily_dollar_volume"])
            for i, r in enumerate(ranked, 1):
                if r["company_id"] == company.id:
                    return {**out, "company": r, "rank_most_liquid": i, "of": len(ranked)}
            return {**out, "company": None,
                    "note": f"{company.name} has fewer than five traded sessions in the lookback, or no price data."}
        most = (params.get("order") or "most_liquid") != "least_liquid"
        rows = sorted(rows, key=lambda r: r["median_daily_dollar_volume"], reverse=most)
        return {**out, "order": "most_liquid" if most else "least_liquid",
                "band_filter": band or None, "exchange_filter": exchange or None,
                "matching": len(rows), "results": rows[:limit]}

    # ------------------------------------------------------------------ #
    # Tool 11: Daily briefing for a user's watchlist
    # ------------------------------------------------------------------ #

    def _daily_briefing(self, params: Dict) -> Dict:
        from core.briefing_prices import (
            add_carried_bases, closes_by_company, index_session, price_block, read_window,
            session_date, window_closes,
        )
        from core.models import Document, Financing, NewsRelease, Watchlist
        from core.trading_calendar import today_et

        if self.user is None or not getattr(self.user, "is_authenticated", False):
            return {"error": "A logged-in user is required to build a watchlist briefing."}

        # The model sometimes sends null or "7 days": int() of either raised
        # and the reader got no briefing at all.
        try:
            days_back = int(params.get("days_back") or 7)
        except (TypeError, ValueError):
            days_back = 7
        days_back = max(1, min(days_back, 60))
        watchlist_name = (params.get("watchlist_name") or "").strip()

        if watchlist_name:
            watchlist = Watchlist.objects.filter(user=self.user, name__icontains=watchlist_name).first()
        else:
            from core.company_scope import find_default_watchlist
            watchlist = find_default_watchlist(self.user)

        if watchlist is None:
            return {
                "found": False,
                "message": (
                    "You don't have any watchlists yet. Add companies to a "
                    "watchlist to get a briefing."
                ),
            }

        companies = list(watchlist.companies.filter(is_deleted=False))
        if not companies:
            return {
                "found": False,
                "watchlist": watchlist.name,
                "message": "This watchlist has no companies in it.",
            }

        # Toronto's date: the droplet is UTC and a day ahead from 8 PM ET.
        today = today_et()
        cutoff_date = today - timedelta(days=days_back)
        briefing = []

        # The dashboard briefing's prices (core/briefing_prices.py), so an
        # answer and the dashboard agree: every company read at one day, the
        # last completed session, with its move in that session and its
        # change over the window ending there. Until 2026-11-24 this gave
        # one unlabelled `change_pct` from the company's first stored close
        # inside the window, the figure the dashboard called "down 15.4%
        # this week" the morning after the stock rose.
        closes = closes_by_company([c.id for c in companies], today, days_back)
        try:
            index_date = index_session()
        except Exception as exc:
            logger.warning("Briefing tool: no index date (%s); the newest close is the session.", exc)
            index_date = None
        session = session_date(closes, today, index_date)
        add_carried_bases(closes, session, days_back)
        # The daily closes behind each window, so a change can be explained
        # by the days it is made of (2026-11-24).
        closes_each = max(3, min(BRIEFING_CLOSES_PER_COMPANY, BRIEFING_CLOSES_TOTAL // len(companies)))

        for company in companies:
            rows = closes.get(company.id, [])
            window = read_window(rows, session, days_back)
            block = price_block(window)
            price = None
            if block:
                price = {
                    "latest_close": block["latest"],
                    "as_of": block["as_of"],
                    "currency": block["currency"],
                    "traded_in_last_session": block["traded_in_session"],
                    "last_session_change_pct": block["day_change_pct"],
                    "previous_close_date": block["previous_date"],
                    "change_pct": block["change_pct"],
                    "change_from_close_of": block["week_from"],
                    "closes": window_closes(rows, window, closes_each),
                }

            news = NewsRelease.objects.filter(
                company=company, release_date__gte=cutoff_date
            ).order_by("-release_date")[:5]

            financings = Financing.objects.filter(
                company=company, is_deleted=False, announced_date__gte=cutoff_date
            ).order_by("-announced_date")[:5]

            documents = Document.objects.filter(
                company=company, created_at__date__gte=cutoff_date
            )
            # The reports server's rule (NI43101ReportsServer._visible_documents):
            # a non-public document is listed to staff only. This listed its
            # title to every reader (found 2026-11-07).
            if not (self.user and (self.user.is_staff or self.user.is_superuser)):
                documents = documents.filter(is_public=True)
            documents = documents.order_by("-created_at")[:5]

            briefing.append({
                "company": company.name,
                "ticker": self._ticker_display(company),
                # The profile, for the answer's Evidence row (socrates._extract).
                "url": f"/companies/{company.id}-{company.slug}" if company.slug else f"/companies/{company.id}",
                "price": price,
                "news_releases": [
                    {
                        "title": n.title,
                        "date": n.release_date.isoformat(),
                        "type": n.get_release_type_display(),
                        "url": n.url,
                    }
                    for n in news
                ],
                "new_financings": [
                    {
                        "type": f.get_financing_type_display(),
                        "status": f.get_status_display(),
                        # Native currency, usually CAD (see Financing model) —
                        # the old "amount_usd" key misrepresented CAD as USD
                        "amount": _f(f.amount_raised_usd),
                        "currency": "native (usually CAD)",
                        "announced_date": f.announced_date.isoformat(),
                    }
                    for f in financings
                ],
                "new_documents": [
                    {
                        "title": d.title,
                        "type": d.get_document_type_display(),
                        "document_date": (
                            d.document_date.isoformat() if d.document_date else None
                        ),
                    }
                    for d in documents
                ],
                "activity_count": len(news) + len(financings) + len(documents),
            })

        # Most active first - that's what the reader wants to see.
        briefing.sort(key=lambda c: c["activity_count"], reverse=True)

        # How the answer names the window. It is given as data, first in the
        # result, and the hint ends on it: told only "not this week" beside
        # each figure, the model kept to it in the company paragraphs and
        # wrote "this week" in its own closing line (live answers of
        # 2026-11-24). The hint's other sentences no longer use the word
        # "week" at all.
        span = "the past day" if days_back == 1 else f"the past {days_back} days"
        period = span
        if session:
            period = f"{span}, to the close of {session.strftime('%A, %B')} {session.day}, {session.year}"

        return {
            "found": True,
            "period": period,
            "watchlist": watchlist.name,
            "window_days": days_back,
            # The day every price below is read at.
            "last_session": session.isoformat() if session else None,
            "company_count": len(companies),
            "companies": briefing,
            "hint": (
                "Write a concise briefing, one short paragraph per company, "
                "leading with the companies that have the most activity. Note "
                "companies with no activity only briefly. "
                "Prices carry two figures, each with its own period: "
                "`last_session_change_pct` is the move in the last completed "
                "trading session (`last_session`) against the close of "
                f"`previous_close_date`; `change_pct` is the change over {span} "
                "to that close, from the close of `change_from_close_of`. Name "
                "the session by its date or weekday, and never give the second "
                "figure as the session's move. "
                "A company with `traded_in_last_session` false has no close on "
                "file for that session (no trade, or the price feed has not "
                "stored one): say it has no close for that day, not that it "
                "did not trade; `as_of` is its last close. `closes` are its "
                "stored closes from the one the window is measured from to the "
                f"session, oldest first (the newest {closes_each} at most), "
                "each after the first with its change against the close before "
                "it; a date missing between two of them is a day with no close "
                f"on file for it. Use them to say how the change over {span} came about "
                "(a fall and a recovery behind a flat figure), and do not "
                "describe a day's move that is not in them. The news, "
                f"financings and documents are those of {span} too; give a "
                "release its date. "
                "Naming the period: everything here covers `period`, which is "
                "not a calendar week. In every sentence of the answer, the "
                "opening line and any closing summary included, write "
                f"\"in {span}\" or \"over {span}\". Do not write \"this week\", "
                "\"the week\" or \"today\" for it."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 3: Unusual trading-volume detector
    # ------------------------------------------------------------------ #

    def _unusual_activity(self, params: Dict) -> Dict:
        from core.models import NewsRelease, StockPrice

        company = self._resolve_company(params.get("company_name"))
        if company is None:
            return {"error": f"Company '{params.get('company_name')}' not found."}
        days_back = _whole(params, "days_back", 90, 30, 365)
        multiple = max(1.5, float(params.get("volume_multiple", 2.5)))
        trail = 20  # trailing trading days for the volume baseline

        # Fetch extra history so early days in the window still have a baseline.
        history = list(StockPrice.get_company_history(company, days=days_back + 45))
        if len(history) < trail + 5:
            return {
                "company": company.name,
                "found": False,
                "message": "Not enough price history to assess unusual volume.",
            }

        news = list(
            NewsRelease.objects.filter(
                company=company, release_date__gte=history[0].date
            ).order_by("release_date")
        )

        scan_start = timezone.localdate() - timedelta(days=days_back)
        flagged = []
        for i in range(trail, len(history)):
            day = history[i]
            if day.date < scan_start or not day.volume:
                continue
            window = [h.volume for h in history[i - trail:i] if h.volume]
            if len(window) < 5:
                continue
            avg = sum(window) / len(window)
            if avg <= 0:
                continue
            ratio = day.volume / avg
            if ratio < multiple:
                continue
            related = [
                n for n in news if abs((n.release_date - day.date).days) <= 2
            ]
            flagged.append({
                "date": day.date.isoformat(),
                "volume": day.volume,
                "trailing_avg_volume": int(avg),
                "volume_ratio": round(ratio, 1),
                "price_change_pct": _f(day.change_percent),
                # Material releases only: any release used to count, so an AGM
                # notice or a conference listing "explained" a spike.
                "explained": any(n.is_material for n in related),
                "related_news": [
                    {
                        "title": n.title,
                        "date": n.release_date.isoformat(),
                        "type": n.get_release_type_display(),
                        "material": n.is_material,
                    }
                    for n in related[:3]
                ],
            })

        flagged.sort(key=lambda d: d["volume_ratio"], reverse=True)
        return {
            "company": company.name,
            "ticker": self._ticker_display(company),
            "found": True,
            "window_days": days_back,
            "volume_multiple": multiple,
            "unusual_days_found": len(flagged),
            "unexplained_count": sum(1 for d in flagged if not d["explained"]),
            "unusual_days": flagged,
            "note": (
                "Days with volume >= the threshold multiple of the trailing "
                "20-day average. 'Unexplained' spikes (no material news "
                "release within +/-2 days; routine releases are listed but do "
                "not count) can signal accumulation, information leaks, or a "
                "sector-wide move."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 4: Dilution history
    # ------------------------------------------------------------------ #

    def _dilution_history(self, params: Dict) -> Dict:
        from core.models import Financing

        company = self._resolve_company(params.get("company_name"))
        if company is None:
            return {"error": f"Company '{params.get('company_name')}' not found."}

        financings = list(
            Financing.objects.filter(
                company=company, is_deleted=False
            ).prefetch_related("structures").order_by("announced_date")
        )
        if not financings:
            return {
                "company": company.name,
                "found": False,
                "message": "No financing records on file for this company.",
            }

        from core.share_terms import current_counts, describe
        from core.views.warrant_radar import live_warrant_terms
        in_current_terms, known = current_counts(company.id, financings)

        today = timezone.localdate()
        rows = []
        total_shares = 0
        total_raised = 0.0
        active_warrant_tranches = 0

        for f in financings:
            # Every class of security the round sold, not its first alone
            # (Financing.securities_issued), counted in today's shares when a
            # consolidation came after it (core/share_terms.py).
            issued = f.securities_issued
            current_terms = in_current_terms.get(f.id)
            # Subscription receipts still in escrow are not shares yet
            # (Financing.receipts_in_escrow): listed, left out of the total.
            in_escrow = bool(f.receipts_in_escrow)
            if not in_escrow:
                total_shares += current_terms or 0
            total_raised += float(f.amount_raised_usd or 0)
            # Every unit class with warrants still outstanding, as the Warrant
            # Radar counts them; the flat columns are the first class alone.
            live = live_warrant_terms(f, today)
            warrant_active = bool(live)
            active_warrant_tranches += len(live)
            strike, expiry = f.warrant_strike_price, f.warrant_expiry_date
            if live and not (expiry and expiry >= today):
                strike, expiry = live[0]
            rows.append({
                "announced_date": f.announced_date.isoformat(),
                "financing_type": f.get_financing_type_display(),
                "status": f.get_status_display(),
                "amount_raised": _f(f.amount_raised_usd),
                "currency": "native (usually CAD)",
                "shares_issued": issued,
                "shares_in_current_terms": current_terms,
                "receipts_in_escrow": in_escrow,
                "price_per_share": _f(f.price_per_share),
                "has_warrants": f.has_warrants,
                "warrant_strike_price": _f(strike),
                "warrant_expiry_date": expiry.isoformat() if expiry else None,
                "warrant_still_outstanding": warrant_active,
                "live_warrant_classes": len(live),
            })

        shares_outstanding = company.shares_outstanding
        issued_pct = None
        if shares_outstanding and total_shares:
            issued_pct = round(total_shares / float(shares_outstanding) * 100, 1)

        return {
            "company": company.name,
            "company_id": company.id,
            "ticker": self._ticker_display(company),
            "found": True,
            "current_shares_outstanding": shares_outstanding,
            "financing_count": len(rows),
            "total_shares_issued_via_financings": total_shares or None,
            # Native currency, usually CAD — the _usd key name was wrong
            "total_capital_raised": round(total_raised, 0),
            "capital_currency": "native (usually CAD)",
            "issued_shares_pct_of_current": issued_pct,
            "active_warrant_tranches": active_warrant_tranches,
            "consolidations": describe(known),
            "financings": rows,
            "note": (
                "'issued_shares_pct_of_current' is shares issued through "
                "recorded financings as a % of current shares outstanding - an "
                "approximate dilution gauge, not an exact float reconstruction. "
                "A round before a consolidation listed under 'consolidations' "
                "is counted in today's shares ('shares_in_current_terms'); "
                "'shares_issued' is the count of its day. "
                "A round with 'receipts_in_escrow' sold subscription receipts "
                "whose proceeds are held in escrow until a condition is met (an "
                "acquisition closing): they are not shares yet, are refunded if "
                "the condition fails, and are left out of the total. "
                "Warrant share counts are not stored, so overhang is reported "
                "as a count of tranches still within their expiry date."
            ),
        }

    # ------------------------------------------------------------------ #
    # Tool 5: Sector capital-flow monitor
    # ------------------------------------------------------------------ #

    def _capital_flow(self, params: Dict) -> Dict:
        from collections import defaultdict

        from core.models import Financing

        days_back = _whole(params, "days_back", 365, 30, 1095)
        commodity = (params.get("commodity") or "").strip().lower()
        cutoff = timezone.localdate() - timedelta(days=days_back)

        financings = list(
            Financing.objects.filter(
                is_deleted=False, announced_date__gte=cutoff
            ).select_related("company")
        )
        commodity_map = self._commodity_map({f.company_id for f in financings})

        if commodity:
            financings = [
                f for f in financings
                if commodity_map.get(f.company_id) == commodity
            ]

        if not financings:
            scope = f" for {commodity}" if commodity else ""
            return {
                "found": False,
                "message": f"No financings found in the last {days_back} days{scope}.",
            }

        months = defaultdict(lambda: {"total": 0.0, "count": 0})
        by_type = defaultdict(lambda: {"total": 0.0, "count": 0})
        by_commodity = defaultdict(lambda: {"total": 0.0, "count": 0})
        grand_total = 0.0

        for f in financings:
            amount = float(f.amount_raised_usd or 0)
            grand_total += amount

            mkey = f.announced_date.strftime("%Y-%m")
            months[mkey]["total"] += amount
            months[mkey]["count"] += 1

            tkey = f.get_financing_type_display()
            by_type[tkey]["total"] += amount
            by_type[tkey]["count"] += 1

            ckey = commodity_map.get(f.company_id) or "unknown"
            by_commodity[ckey]["total"] += amount
            by_commodity[ckey]["count"] += 1

        monthly_trend = [
            {
                "month": m,
                "total_raised_usd": round(v["total"], 0),
                "financing_count": v["count"],
                "avg_raise_usd": (
                    round(v["total"] / v["count"], 0) if v["count"] else None
                ),
            }
            for m, v in sorted(months.items())
        ]

        def _ranked(bucket, key_name):
            return [
                {key_name: k, "total_usd": round(v["total"], 0), "count": v["count"]}
                for k, v in sorted(bucket.items(), key=lambda x: -x[1]["total"])
            ]

        return {
            "found": True,
            "window_days": days_back,
            "commodity_filter": commodity or None,
            "total_raised_usd": round(grand_total, 0),
            "total_financings": len(financings),
            "avg_raise_usd": round(grand_total / len(financings), 0),
            "monthly_trend": monthly_trend,
            "by_financing_type": _ranked(by_type, "financing_type"),
            "by_commodity": _ranked(by_commodity, "commodity"),
        }

    # ------------------------------------------------------------------ #
    # Tool 10: Peer valuation screener (market cap per resource ounce)
    # ------------------------------------------------------------------ #

    def _peer_valuation(self, params: Dict) -> Dict:
        from collections import defaultdict
        from core.models import Company, Project, ResourceEstimate

        commodity = (params.get("commodity") or "").strip().lower()
        country = (params.get("country") or "").strip()
        limit = _whole(params, "limit", 25, 1, 100)

        # Only companies that have both a market cap and a resource estimate
        # are candidates - everything else can't be valued per ounce.
        companies_with_resources = set(
            ResourceEstimate.objects.values_list(
                "project__company_id", flat=True
            ).distinct()
        )
        # Active companies only: an inactive row keeps whatever cap and share
        # count it was left with (Dolly Varden Silver, inactive, ranked
        # fifth-cheapest gold junior on a stored 16,000,000 shares until
        # 2026-11-27).
        companies = Company.objects.filter(
            is_deleted=False, is_active=True, market_cap_usd__gt=0, id__in=companies_with_resources
        )

        if commodity or country:
            proj_qs = Project.objects.all()
            if commodity:
                proj_qs = proj_qs.filter(primary_commodity=commodity)
            if country:
                proj_qs = proj_qs.filter(country__icontains=country)
            companies = companies.filter(
                id__in=set(proj_qs.values_list("company_id", flat=True))
            )

        companies = list(companies[:400])
        if not companies:
            return {"found": False, "message": "No companies matched the filters."}

        # Two queries for every project and every estimate (one per company
        # plus one per project until 2026-10-24: ~1,600 on a request thread).
        # Per project, only the most recent report's additive categories count.
        projects_by_company: Dict[int, List[int]] = defaultdict(list)
        for pid, cid in Project.objects.filter(company__in=companies).values_list("id", "company_id"):
            projects_by_company[cid].append(pid)
        all_project_ids = [pid for pids in projects_by_company.values() for pid in pids]
        latest_date: Dict[int, Any] = {}
        oz_by_project: Dict[int, float] = defaultdict(float)
        for est in (ResourceEstimate.objects.filter(project_id__in=all_project_ids)
                    .order_by("project_id", "-report_date")
                    .values("project_id", "report_date", "category", "gold_ounces")):
            pid = est["project_id"]
            if pid not in latest_date:
                latest_date[pid] = est["report_date"]
            if (est["report_date"] == latest_date[pid]
                    and est["category"] in ADDITIVE_RESOURCE_CATEGORIES):
                oz_by_project[pid] += float(est["gold_ounces"] or 0)

        results = []
        for company in companies:
            projects = projects_by_company.get(company.id, [])
            total_oz = sum(oz_by_project.get(pid, 0.0) for pid in projects)

            if total_oz <= 0:
                continue
            mcap = float(company.market_cap_usd)
            results.append({
                "company": company.name,
                "company_id": company.id,
                "url": company.profile_path,
                "ticker": self._ticker_display(company),
                "market_cap_usd": round(mcap, 0),
                "total_resource_gold_oz": round(total_oz, 0),
                "market_cap_per_oz": round(mcap / total_oz, 2),
                "project_count": len(projects),
            })

        if not results:
            return {
                "found": False,
                "message": (
                    "No companies with both a market cap and gold resource "
                    "ounces matched the filters."
                ),
            }

        results.sort(key=lambda r: r["market_cap_per_oz"])
        per_oz_values = [r["market_cap_per_oz"] for r in results]

        return {
            "found": True,
            "commodity_filter": commodity or "gold-bearing",
            "country_filter": country or None,
            "companies_ranked": len(results),
            "median_market_cap_per_oz": round(statistics.median(per_oz_values), 2),
            "cheapest": results[0],
            "most_expensive": results[-1],
            "results": results[:limit],
            "note": (
                "market_cap_per_oz = market cap / contained gold ounces from "
                "each project's most recent resource estimate (Inferred + "
                "Indicated + Measured). Lower = cheaper per ounce in the "
                "ground. This uses market cap, not enterprise value (ignores "
                "cash/debt), and counts gold only - no silver/copper credits."
            ),
        }
