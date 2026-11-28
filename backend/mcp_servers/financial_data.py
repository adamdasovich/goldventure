"""
Financial Data MCP Server
Provides tools for querying market data, financings, and investor information
"""

import logging
from typing import Dict, List, Any
from .base import BaseMCPServer
from django.db.models import Sum, Avg, Max, Min, Q, F, Count
from django.db.models.functions import TruncDate
from core.models import Company, Financing, MarketData, StockPrice
from core.trading_calendar import today_et
from datetime import datetime, timedelta
from decimal import Decimal

logger = logging.getLogger(__name__)

# financial_list_financings: rows a call returns. The chat client's result
# filter keeps a list to 30 rows unless the call itself asked for more
# (client_optimized._declared_limit reads `limit`), so the default is the
# 30 it would keep and a longer list is asked for by name.
LIST_FINANCINGS_DEFAULT = 30
LIST_FINANCINGS_MAX = 100


def _day(value, name: str):
    """A YYYY-MM-DD argument as a date, None when absent."""
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        raise ValueError(f'{name} must be YYYY-MM-DD')


def financing_structures(financing) -> List[Dict[str, Any]]:
    """A financing's security classes (FinancingStructure: working-capital or
    flow-through, shares or units), each with its own size, price and warrant
    terms. The flat columns on Financing mirror only the primary one, so a
    round with flow-through units at a premium read as one price before
    2026-11-07. Uses a prefetch of `structures` when the caller made one."""
    def num(v):
        return float(v) if v is not None else None
    return [{
        'kind': s.get_kind_display(),
        'amount': num(s.amount),
        'price': num(s.price),
        'securities': s.securities_count,
        'warrants_per_unit': num(s.warrants_per_unit),
        'warrant_strike': num(s.warrant_strike_price),
        'warrant_expiry': s.warrant_expiry_date.isoformat() if s.warrant_expiry_date else None,
    } for s in financing.structures.all()]


class FinancialDataServer(BaseMCPServer):
    """
    MCP Server for financial and market data queries.
    Provides tools to query stock prices, financings, investors, and market analytics.
    """

    def _register_tools(self):
        """Register all financial data tools"""

        # Tool 1: Get current market data for a company
        self.register_tool(
            name="financial_get_market_data",
            description=(
                "Get current or recent market data for a mining company including "
                "stock price, market capitalization, volume, and shares outstanding."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "company_name": {
                        "type": "string",
                        "description": "Company name or ticker symbol"
                    },
                    "days": {
                        "type": "integer",
                        "description": "Number of days of historical data (default: 1 for latest)",
                        "default": 1
                    }
                },
                "required": ["company_name"]
            },
            handler=self._get_market_data
        )

        # Tool 2: List all financings
        self.register_tool(
            name="financial_list_financings",
            description=(
                "Capital raises on file, newest first. Filter by company, type, minimum amount, "
                "open or closed (status), and by when a round was announced or closed "
                "(announced_since / closed_since, YYYY-MM-DD). Use for 'placements announced in the "
                "past 7 days' (announced_since), 'which financings are open right now' (status open, "
                "limit 100), 'what closed last month' (closed_since and closed_until). Each row has the amount, "
                "status, dates and every security class with its own price and warrant terms; "
                "closing_date on a round that is not closed is its expected closing date. "
                "total_count is every match: when it is more than `returned`, narrow the filters "
                "or raise limit."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "company_name": {
                        "type": "string",
                        "description": "Filter by company name (partial match)"
                    },
                    "financing_type": {
                        "type": "string",
                        "enum": [code for code, _ in Financing.FINANCING_TYPES],
                        "description": "How the round is sold. Flow-through is a class of a round (its structures), not a type."
                    },
                    "min_amount": {
                        "type": "number",
                        "description": "Minimum amount raised (in millions)"
                    },
                    "status": {
                        "type": "string",
                        "enum": ["open", "closed", "all"],
                        "description": "open = not closed and not cancelled, as /open-financings lists them; closed = closed. Default all"
                    },
                    "announced_since": {
                        "type": "string",
                        "description": "Announced on or after this day, YYYY-MM-DD"
                    },
                    "announced_until": {
                        "type": "string",
                        "description": "Announced on or before this day, YYYY-MM-DD"
                    },
                    "closed_since": {
                        "type": "string",
                        "description": "Closed on or after this day, YYYY-MM-DD (closed rounds only)"
                    },
                    "closed_until": {
                        "type": "string",
                        "description": "Closed on or before this day, YYYY-MM-DD (closed rounds only)"
                    },
                    "recent_only": {
                        "type": "boolean",
                        "description": "Only rounds announced or closed in the last 12 months",
                        "default": False
                    },
                    "sort": {
                        "type": "string",
                        "enum": ["announced", "closed", "amount"],
                        "description": "Newest announced first (default), latest closing first (the default when asking for closed rounds), or largest first"
                    },
                    "limit": {
                        "type": "integer",
                        "description": f"Rows (default {LIST_FINANCINGS_DEFAULT}, max {LIST_FINANCINGS_MAX})"
                    }
                },
                "required": []
            },
            handler=self._list_financings
        )

        # Tool 3: Get financing summary for a company
        self.register_tool(
            name="financial_get_company_financings",
            description=(
                "Get complete financing history and summary for a specific company. "
                "Shows total capital raised, number of financings, average raise size, and details."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "company_name": {
                        "type": "string",
                        "description": "Company name or ticker symbol"
                    }
                },
                "required": ["company_name"]
            },
            handler=self._get_company_financings
        )

        # Tool 5: Market analytics - compare companies
        self.register_tool(
            name="financial_compare_market_caps",
            description=(
                "Compare market capitalizations and valuations across all mining companies. "
                "Returns ranking by market cap, enterprise value metrics, and relative comparisons."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "sort_by": {
                        "type": "string",
                        "description": "Sort by: market_cap, price, volume",
                        "default": "market_cap"
                    }
                },
                "required": []
            },
            handler=self._compare_market_caps
        )

        # Tool 6: Top price movers across all companies
        self.register_tool(
            name="financial_top_movers",
            description=(
                "Find the top stock price movers (gainers and losers) across ALL companies "
                "over a given period. Returns companies ranked by percentage price change. "
                "Use when user asks which stock moved the most, biggest gainers/losers, "
                "or price performance comparisons. Does NOT require a company name."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "Number of days to measure change over (default 7, use 1 for today, 30 for month)",
                        "default": 7
                    },
                    "top_n": {
                        "type": "integer",
                        "description": "Number of top movers to return per category (default 10)",
                        "default": 10
                    },
                    "direction": {
                        "type": "string",
                        "description": "Filter by direction: 'gainers', 'losers', or 'both' (default 'both')",
                        "default": "both"
                    }
                },
                "required": []
            },
            handler=self._top_movers
        )

        # Tool 7: Financing analytics
        self.register_tool(
            name="financial_financing_analytics",
            description=(
                "Get aggregate financing statistics and trends across all companies. "
                "Shows total capital raised, average deal size, financing trends by type."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "period_months": {
                        "type": "integer",
                        "description": "Period to analyze in months (default: 12)",
                        "default": 12
                    }
                },
                "required": []
            },
            handler=self._financing_analytics
        )

    # =============================================================================
    # TOOL HANDLERS
    # =============================================================================

    def _get_market_data(self, company_name: str, days: int = 1) -> Dict:
        """Get market data for a company from MarketData or StockPrice tables"""
        try:
            # Find company
            company = Company.objects.filter(
                Company.identity_q(company_name)
            ).first()

            if not company:
                return {"error": f"Company '{company_name}' not found"}

            # Try MarketData first, then fall back to StockPrice
            market_data = MarketData.objects.filter(
                company=company
            ).order_by('-date')[:days]

            source_table = "MarketData"

            # If no MarketData, try StockPrice table
            if not market_data.exists():
                market_data = StockPrice.objects.filter(
                    company=company
                ).order_by('-date')[:days]
                source_table = "StockPrice"

            if not market_data.exists():
                return {
                    "company": company.name,
                    "ticker": company.ticker_symbol,
                    "message": "No market data available"
                }

            data_list = []
            for md in market_data:
                entry = {
                    "date": md.date.isoformat(),
                    "open": float(md.open_price) if md.open_price else None,
                    "high": float(md.high_price) if md.high_price else None,
                    "low": float(md.low_price) if md.low_price else None,
                    "close": float(md.close_price),
                    "volume": md.volume
                }
                # Include change data if available
                if hasattr(md, 'change_amount') and md.change_amount:
                    entry["change"] = float(md.change_amount)
                if hasattr(md, 'change_percent') and md.change_percent:
                    entry["change_percent"] = float(md.change_percent)
                if hasattr(md, 'currency'):
                    entry["currency"] = md.currency
                data_list.append(entry)

            latest = market_data.first()

            result = {
                "company": company.name,
                "ticker": company.ticker_symbol,
                "exchange": company.exchange,
                "source": source_table,
                "latest": {
                    "date": latest.date.isoformat(),
                    "open": float(latest.open_price) if latest.open_price else None,
                    "high": float(latest.high_price) if latest.high_price else None,
                    "low": float(latest.low_price) if latest.low_price else None,
                    "close": float(latest.close_price),
                    "volume": latest.volume
                },
                "historical": data_list if days > 1 else None
            }

            # Add change data to latest if available
            if hasattr(latest, 'change_amount') and latest.change_amount:
                result["latest"]["change"] = float(latest.change_amount)
            if hasattr(latest, 'change_percent') and latest.change_percent:
                result["latest"]["change_percent"] = float(latest.change_percent)
            if hasattr(latest, 'currency'):
                result["latest"]["currency"] = latest.currency

            return result

        except Exception as e:
            logger.error(f"Financial data error: {str(e)}")
            return {"error": "Failed to retrieve financial data. Please try again."}

    def _list_financings(self, company_name: str = None, financing_type: str = None,
                        min_amount: float = None, recent_only: bool = False,
                        status: str = None, announced_since: str = None, announced_until: str = None,
                        closed_since: str = None, closed_until: str = None,
                        sort: str = None, limit: int = None) -> Dict:
        """Rounds on file by company, type, size, open or closed, and the
        days they were announced or closed; newest first.

        Until 2026-11-27 the one date argument was `recent_only`, a closing
        date in the last year, which dropped every open round with no
        expected closing date; rows came in closing-date order and the chat
        client's result filter cut 50 of them to about 30. Asked for the
        placements announced in the past 7 days, Socrates was handed 31 of
        542 rounds and listed 6 of the 13 on file; asked what was open, it
        answered from the last Weekly Snapshot."""
        try:
            today = today_et()
            try:
                days = {name: _day(value, name) for name, value in (
                    ('announced_since', announced_since), ('announced_until', announced_until),
                    ('closed_since', closed_since), ('closed_until', closed_until))}
                limit = max(1, min(int(limit or LIST_FINANCINGS_DEFAULT), LIST_FINANCINGS_MAX))
            except (TypeError, ValueError) as exc:
                return {"error": str(exc)}

            queryset = Financing.objects.filter(is_deleted=False)
            applied: Dict[str, Any] = {}

            # Apply filters
            if company_name:
                queryset = queryset.filter(
                    Company.identity_q(company_name, 'company__')
                )
                applied['company_name'] = company_name

            if financing_type:
                queryset = queryset.filter(financing_type=financing_type)
                applied['financing_type'] = financing_type

            if min_amount:
                queryset = queryset.filter(amount_raised_usd__gte=min_amount * 1_000_000)
                applied['min_amount_millions'] = min_amount

            # Open as /open-financings lists it, less a cancelled round. A
            # row's own status word (announced, closing, cancelled) is taken
            # too: the rows carry it under the same name.
            status = (status or 'all').strip().lower()
            if status == 'open':
                queryset = queryset.filter(is_closed=False).exclude(status='cancelled')
            elif status == 'closed':
                queryset = queryset.filter(is_closed=True)
            elif status in ('announced', 'closing', 'cancelled'):
                queryset = queryset.filter(status=status, is_closed=False)
            elif status != 'all':
                return {"error": f"status must be open, closed or all, not '{status}'"}
            if status != 'all':
                applied['status'] = status

            if days['announced_since']:
                queryset = queryset.filter(announced_date__gte=days['announced_since'])
            if days['announced_until']:
                queryset = queryset.filter(announced_date__lte=days['announced_until'])
            # closing_date on an open round is the day it expects to close,
            # so a window on closings reads closed rounds only.
            closed_window = bool(days['closed_since'] or days['closed_until'])
            if closed_window:
                queryset = queryset.filter(is_closed=True)
                if days['closed_since']:
                    queryset = queryset.filter(closing_date__gte=days['closed_since'])
                if days['closed_until']:
                    queryset = queryset.filter(closing_date__lte=days['closed_until'])
            applied.update({name: day.isoformat() for name, day in days.items() if day})

            if recent_only:
                one_year_ago = today - timedelta(days=365)
                queryset = queryset.filter(Q(announced_date__gte=one_year_ago) | Q(closing_date__gte=one_year_ago))
                applied['recent_only'] = True

            orders = {
                'announced': ('-announced_date', '-id'),
                'closed': (F('closing_date').desc(nulls_last=True), '-announced_date', '-id'),
                'amount': ('-amount_raised_usd', '-id'),
            }
            sort = (sort or ('closed' if closed_window or status == 'closed' else 'announced')).strip().lower()
            if sort not in orders:
                return {"error": f"sort must be announced, closed or amount, not '{sort}'"}

            financings = (queryset.select_related('company').prefetch_related('structures')
                          .order_by(*orders[sort]))
            total = financings.count()

            result = {
                "total_count": total,
                "returned": min(total, limit),
                "filters": applied,
                "sort": sort,
                "as_of": today.isoformat(),
                "financings": []
            }
            if total > limit:
                result["note"] = (f"{total - limit} more rounds match and are not listed: narrow the dates "
                                  f"or filters, or raise limit (max {LIST_FINANCINGS_MAX}).")

            for f in financings[:limit]:
                result["financings"].append({
                    "company": f.company.name,
                    "company_id": f.company_id,
                    "ticker": f.company.ticker_symbol,
                    "type": f.financing_type,
                    "amount_raised": float(f.amount_raised_usd),
                    "price_per_share": float(f.price_per_share) if f.price_per_share else None,
                    # NULL for an announced round with no expected closing
                    # date (an unguarded isoformat() once crashed the whole
                    # tool); on any round not closed it is the expected date.
                    "closing_date": f.closing_date.isoformat() if f.closing_date else None,
                    "announced_date": f.announced_date.isoformat() if f.announced_date else None,
                    "status": f.status,
                    # Open vs closed as /open-financings counts it; the chat
                    # tier gate (tool_gates._financings) previews open rounds only.
                    "is_closed": bool(f.is_closed),
                    "structures": financing_structures(f),
                    # The release that announced the round: the Evidence
                    # panel's link for it (socrates._extract). Until
                    # 2026-11-27 a list of rounds came with nothing to open.
                    "press_release_url": f.press_release_url or None,
                })

            # Add summary: every match, not only the rows listed
            if total:
                total_raised = financings.aggregate(total=Sum('amount_raised_usd'))['total']
                avg_raise = financings.aggregate(avg=Avg('amount_raised_usd'))['avg']

                # The total mixes every type of round that matched: on
                # 2026-11-27 "40 open financings, roughly $988 million" was
                # 31 placements of C$292.1M beside debt facilities, a base
                # shelf and royalties. Each type's own count and total.
                by_type = {
                    row['financing_type']: {"rounds": row['n'], "total_raised": float(row['amount'] or 0)}
                    for row in (financings.order_by().values('financing_type')
                                .annotate(n=Count('id'), amount=Sum('amount_raised_usd')))
                }
                result["summary"] = {
                    "rounds": total,
                    "total_raised": float(total_raised or 0),
                    "average_raise": float(avg_raise or 0),
                    "by_type": dict(sorted(by_type.items(), key=lambda kv: -kv[1]["total_raised"])),
                    # Amounts are stored in the financing's NATIVE currency,
                    # usually CAD (see the Financing model docstring) — the
                    # old "USD" label misstated CAD figures by ~38%
                    "currency": "native (usually CAD)"
                }

            return result

        except Exception as e:
            logger.error(f"Financial data error: {str(e)}")
            return {"error": "Failed to retrieve financial data. Please try again."}

    def _get_company_financings(self, company_name: str) -> Dict:
        """Get complete financing history for a company"""
        try:
            # Find company
            company = Company.objects.filter(
                Company.identity_q(company_name)
            ).first()

            if not company:
                return {"error": f"Company '{company_name}' not found"}

            financings = Financing.objects.filter(
                company=company, is_deleted=False
            ).order_by('-closing_date')

            if not financings.exists():
                return {
                    "company": company.name,
                    "ticker": company.ticker_symbol,
                    "message": "No financing history available"
                }

            # Calculate summary
            total_raised = financings.aggregate(total=Sum('amount_raised_usd'))['total']
            avg_raise = financings.aggregate(avg=Avg('amount_raised_usd'))['avg']

            # Count by type
            type_breakdown = {}
            for f_type in financings.values('financing_type').annotate(
                count=Count('id'),
                total=Sum('amount_raised_usd')
            ):
                type_breakdown[f_type['financing_type']] = {
                    "count": f_type['count'],
                    "total_raised": float(f_type['total'])
                }

            return {
                "company": company.name,
                "ticker": company.ticker_symbol,
                "summary": {
                    "total_financings": financings.count(),
                    "total_raised": float(total_raised or 0),
                    "average_raise": float(avg_raise or 0),
                    # Native currency (usually CAD) — see Financing model note
                    "currency": "native (usually CAD)"
                },
                "by_type": type_breakdown,
                "financings": [
                    {
                        "type": f.financing_type,
                        "amount": float(f.amount_raised_usd),
                        "price_per_share": float(f.price_per_share) if f.price_per_share else None,
                        # NULL for announced rounds — unguarded isoformat()
                        # crashed the tool on any company with an open round
                        "closing_date": f.closing_date.isoformat() if f.closing_date else None,
                        "announced_date": f.announced_date.isoformat() if f.announced_date else None,
                        "status": f.status,
                    }
                    for f in financings
                ]
            }

        except Exception as e:
            logger.error(f"Financial data error: {str(e)}")
            return {"error": "Failed to retrieve financial data. Please try again."}

    def _compare_market_caps(self, sort_by: str = "market_cap") -> Dict:
        """Compare market capitalizations across companies"""
        try:
            # Get latest market data for each company
            companies = Company.objects.filter(is_active=True)

            comparisons = []
            for company in companies:
                latest_data = MarketData.objects.filter(
                    company=company
                ).order_by('-date').first()

                if latest_data:
                    # market_cap included and used for ranking — the old code
                    # never read it and silently substituted a PRICE ranking,
                    # so a $0.30 stock with 500M shares ranked below a $5
                    # stock with 10M shares in a "market cap" comparison
                    mcap = latest_data.market_cap_usd or company.market_cap_usd
                    comparisons.append({
                        "company": company.name,
                        "ticker": company.ticker_symbol,
                        "market_cap_usd": float(mcap) if mcap else None,
                        "price": float(latest_data.close_price),
                        "volume": latest_data.volume,
                        "date": latest_data.date.isoformat()
                    })

            # Sort
            if sort_by == "price":
                comparisons.sort(key=lambda x: x["price"], reverse=True)
            elif sort_by == "volume":
                comparisons.sort(key=lambda x: x["volume"] or 0, reverse=True)
            else:
                comparisons.sort(key=lambda x: x["market_cap_usd"] or 0, reverse=True)

            # Add rankings
            for idx, comp in enumerate(comparisons, 1):
                comp["rank"] = idx

            return {
                "total_companies": len(comparisons),
                "sorted_by": sort_by,
                "companies": comparisons
            }

        except Exception as e:
            logger.error(f"Financial data error: {str(e)}")
            return {"error": "Failed to retrieve financial data. Please try again."}

    def _top_movers(self, days: int = 7, top_n: int = 10, direction: str = "both") -> Dict:
        """Find top stock price movers across all companies"""
        try:
            today = datetime.now().date()
            start_date = today - timedelta(days=days)

            companies = list(Company.objects.filter(
                is_active=True,
                ticker_symbol__isnull=False
            ).exclude(ticker_symbol='').only('id', 'name', 'slug', 'ticker_symbol', 'exchange'))
            ids = [c.id for c in companies]

            # Four queries instead of four per company (~1,600 on a request
            # thread until 2026-10-24): the newest row per company, Postgres
            # DISTINCT ON, from MarketData with StockPrice as the fallback.
            # Look back a few extra days before start_date for weekends and
            # holidays.
            lookback = start_date - timedelta(days=5)

            def newest_per_company(model, **window):
                rows = (model.objects.filter(company_id__in=ids, **window)
                        .order_by('company_id', '-date')
                        .distinct('company_id')
                        .values('company_id', 'date', 'close_price', 'volume'))
                return {r['company_id']: r for r in rows}

            latest_by = newest_per_company(StockPrice)
            latest_by.update(newest_per_company(MarketData))
            earlier_by = newest_per_company(StockPrice, date__gte=lookback, date__lte=start_date)
            earlier_by.update(newest_per_company(MarketData, date__gte=lookback, date__lte=start_date))

            movers = []
            for company in companies:
                latest = latest_by.get(company.id)
                earlier = earlier_by.get(company.id)
                if not latest or not earlier or not earlier['close_price']:
                    continue

                latest_price = float(latest['close_price'])
                earlier_price = float(earlier['close_price'])

                if earlier_price == 0:
                    continue

                pct_change = ((latest_price - earlier_price) / earlier_price) * 100
                dollar_change = latest_price - earlier_price

                ticker = company.ticker_symbol or ''
                exchange = company.exchange or ''
                ticker_display = f"{ticker}.{exchange.upper()}" if ticker and exchange else ticker

                movers.append({
                    "company": company.name,
                    # The company's page: what the Evidence panel links for
                    # a mover (nothing to open under the table until 2026-11-27).
                    "company_id": company.id,
                    "url": company.profile_path,
                    "ticker": ticker_display,
                    "current_price": latest_price,
                    "previous_price": earlier_price,
                    "change_dollar": round(dollar_change, 4),
                    "change_percent": round(pct_change, 2),
                    "current_date": latest['date'].isoformat(),
                    "previous_date": earlier['date'].isoformat(),
                    "volume": latest['volume'],
                })

            if not movers:
                return {
                    "message": f"No price data available for comparison over {days} days",
                    "gainers": [],
                    "losers": []
                }

            # Sort by percentage change
            gainers = sorted(movers, key=lambda x: x["change_percent"], reverse=True)
            losers = sorted(movers, key=lambda x: x["change_percent"])

            result = {
                "period": f"{days} days",
                "total_companies_analyzed": len(movers),
            }

            if direction in ("both", "gainers"):
                result["top_gainers"] = gainers[:top_n]
            if direction in ("both", "losers"):
                result["top_losers"] = [l for l in losers[:top_n] if l["change_percent"] < 0]

            return result

        except Exception as e:
            logger.error(f"Top movers error: {str(e)}")
            return {"error": "Failed to calculate top movers. Please try again."}

    def _financing_analytics(self, period_months: int = 12) -> Dict:
        """Get financing analytics and trends"""
        try:
            # Date range
            end_date = datetime.now().date()
            start_date = end_date - timedelta(days=period_months * 30)

            financings = Financing.objects.filter(
                closing_date__gte=start_date,
                closing_date__lte=end_date
            )

            if not financings.exists():
                return {
                    "period": f"{period_months} months",
                    "message": "No financings in this period"
                }

            # Aggregate statistics
            total_raised = financings.aggregate(total=Sum('amount_raised_usd'))['total']
            avg_raise = financings.aggregate(avg=Avg('amount_raised_usd'))['avg']
            max_raise = financings.aggregate(max=Max('amount_raised_usd'))['max']
            min_raise = financings.aggregate(min=Min('amount_raised_usd'))['min']

            # By type
            by_type = {}
            for f_type in financings.values('financing_type').annotate(
                count=Count('id'),
                total=Sum('amount_raised_usd')
            ).order_by('-total'):
                by_type[f_type['financing_type']] = {
                    "count": f_type['count'],
                    "total_raised": float(f_type['total']),
                    "percentage": float(f_type['total']) / float(total_raised) * 100
                }

            # Top companies by capital raised
            top_companies = financings.values(
                'company__name', 'company__ticker_symbol'
            ).annotate(
                total=Sum('amount_raised_usd'),
                count=Count('id')
            ).order_by('-total')[:5]

            return {
                "period": {
                    "months": period_months,
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat()
                },
                "summary": {
                    "total_financings": financings.count(),
                    "total_raised": float(total_raised),
                    "average_raise": float(avg_raise),
                    "largest_raise": float(max_raise),
                    "smallest_raise": float(min_raise),
                    "currency": "USD"
                },
                "by_type": by_type,
                "top_companies": [
                    {
                        "company": tc['company__name'],
                        "ticker": tc['company__ticker_symbol'],
                        "total_raised": float(tc['total']),
                        "number_of_raises": tc['count']
                    }
                    for tc in top_companies
                ]
            }

        except Exception as e:
            logger.error(f"Financial data error: {str(e)}")
            return {"error": "Failed to retrieve financial data. Please try again."}
