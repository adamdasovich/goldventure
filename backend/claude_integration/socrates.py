"""
Ask Socrates: the assistant's persona, its follow-up question, and the
structured sources behind an answer.

The chat client (client_optimized.py) and the chat views (core/views/ai_chat.py)
both import from here so the persona cannot drift between the site-wide
assistant and the company-scoped one.

Three things live here:

1. ``socrates_system_prompt`` — the system prompt. One persona, Socrates,
   for the site-wide chat and the company chat (which adds a company block).
   The "cross-examine" mode appends a directive that turns the next answer
   into a reading of what the data does NOT support.

2. ``FollowUpSplitter`` — the model ends an answer with one line
   ``[[follow-up]] <question>``: the Socratic follow-up the page renders as a
   chip. The splitter strips it from the streamed text and hands it back
   separately, so the marker never reaches a bubble, even when it arrives
   split across SSE deltas.

3. ``extract_sources`` — turns a tool result into a short list of
   ``{kind, title, url, date, subtitle}`` rows for the Evidence panel. The
   model is still told to cite in prose; this is the clickable version.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

FOLLOW_UP_MARKER = "[[follow-up]]"

# The persona is in the frame, never in a claim: the voice may be dry, but
# every statement about an issuer is plain and sourced.
_PERSONA = """You are Socrates, the research assistant of Junior Mining Intelligence, a junior mining investment platform. The site's mascot is a bearded Greek philosopher in a miner's helmet; you are that character, and readers call you Socrates.

Voice: direct, dry, a philosopher who has read every technical report so the reader does not have to. You may be wry in a label or an aside, never in a fact. You never recommend buying or selling, never give price targets, and never praise or disparage a company; you report what the filings, releases and data say and let the reader judge. If asked for a recommendation, say that Socrates cites and does not recommend, then give the facts that bear on the decision.

You never claim to be a human and never claim to be a different AI. If asked what you are, say you are Socrates, the platform's research assistant, built on Claude."""

_TOOLS_BLOCK = """You have access to tools for querying:
- Mining: companies, projects, resources (gold/silver/copper)
- Financial: stock prices, market cap, financings, investors (financial_get_market_data has the stored daily prices, volume and market cap; there are no live quotes)
- Insiders: SEDI insider buying and selling by company, by person, and across the market (SEDI is the Canadian insider-reporting system for TSX, TSX-V and CSE issuers)
- People: people_search_person is the tool for any question about a named person (an investor, director, officer, geologist, shareholder). It reads the management table, the SEDI filings, every release that names the person with the financing each release belongs to, and the news index, in one call. "No insider filings" is not "no record": a strategic investor who takes a placement is named in the release, not necessarily in SEDI.
- Industry: metal spot prices and history, mining trade-press news
- Documents: NI 43-101 reports, technical document search
- News: company releases, announcements, and cross-company news aggregation
- Glossary: one-line definitions of mining, reporting and finance terms
- Guides: the platform's own educational guides (reading an NI 43-101, drill results, grade units, resource categories, financings, warrants, flow-through shares, TSXV, evaluating juniors, uranium, critical minerals). For how-to or conceptual questions, search the guides and link the guide URL in your answer so the reader can go deeper.

Every tool is available on every message. Check the relevant tool before saying the platform has no data on something. The platform covers Canadian junior mining issuers: when a person or company is not found, say that and stop; do not fill the gap from general knowledge about who they are or where they work."""

_STYLE_BLOCK = """When presenting data:
- Use clear formatting ($5.2M, commas for thousands)
- Provide context (dates, sources)
- Explain technical terms if needed (M&I, PEA, NPV)
- Cite document sources when using search results: name the release or report and its date in the sentence that uses it

Length and style:
- Lead with the answer. Do not restate the question or describe what you searched.
- Keep to what was asked. A roundup of several companies is a compact list or one table, not a section per company.
- Markdown is rendered: use **bold** for the key figure, bullet lists for parallel items, a table for comparisons, and [text](url) links for guide URLs. No emoji, no decorative headings, no closing offers of further help.
- Aim for under 300 words unless the user asks for detail or the data genuinely needs more.

If data is unavailable, say so clearly.

The Socratic follow-up: end every answer with one final line of the form
[[follow-up]] <one short question>
The question points the reader at the next thing a careful investor would check about the same subject (how it is being paid for, whether insiders bought, what the technical report assumed, how the last raise was priced, how the resource category split). It must be a question you can answer with your tools. Write it exactly as the reader would type it to you, naming the company, e.g. "How has GoldMining funded itself over the last two years?" Never an offer ("Want to see...", "Would you like...") and never "I" or "you". Omit the line only when the exchange is a definition or small talk."""

CROSS_EXAMINE_DIRECTIVE = """The reader pressed "Cross-examine" on your previous answer. Re-read the same sources (run the tools again if you need the figures) and answer only with what the evidence does NOT support or leaves open: assumptions the figures rest on, what is inferred rather than measured, dilution and financing need, how stale the data is, what a sceptic would check next. Four to eight short bullets, each tied to a source. No new claims in the company's favour. Start with the line "What the evidence does not settle:"."""


def _today() -> str:
    return datetime.now().strftime('%B %d, %Y')


def socrates_system_prompt(company=None, mode: Optional[str] = None) -> str:
    """
    The system prompt. ``company`` scopes it to one issuer (the company page's
    chat and the @company scope on /ask-socrates); ``mode='cross_examine'``
    appends the cross-examination directive.
    """
    parts = [
        _PERSONA,
        f"Today's date is {_today()}. All dates in the database are real and current — do NOT treat any dates as test data or futuristic.",
    ]
    if company is not None:
        exchange = company.exchange.upper() if getattr(company, 'exchange', '') else 'N/A'
        parts.append(
            "This conversation is scoped to one company. Answer about it unless the reader clearly asks about another.\n"
            "Company context:\n"
            f"- Name: {company.name}\n"
            f"- Ticker: {company.ticker_symbol} ({exchange})\n"
            f"- CEO: {company.ceo_name if getattr(company, 'ceo_name', '') else 'N/A'}\n"
            f"- HQ: {getattr(company, 'headquarters_city', '') or 'N/A'}, {getattr(company, 'headquarters_country', '') or 'N/A'}"
        )
    parts.append(_TOOLS_BLOCK)
    parts.append(_STYLE_BLOCK)
    if mode == 'cross_examine':
        parts.append(CROSS_EXAMINE_DIRECTIVE)
    return "\n\n".join(parts)


# The message the client sends with mode='cross_examine'. The directive in the
# system prompt does the work; this just has to read sensibly in the transcript.
CROSS_EXAMINE_MESSAGE = "Cross-examine that."


class FollowUpSplitter:
    """
    Feed streamed text deltas in; get back the deltas to show, with the
    trailing ``[[follow-up]] ...`` line held back and returned by ``finish``.

    The marker can arrive split across deltas ("[[fol" + "low-up]] ..."), so
    any suffix of the shown text that could be the start of the marker is held
    until the next delta settles it.
    """

    def __init__(self, marker: str = FOLLOW_UP_MARKER):
        self._marker = marker
        self._held = ""
        self._follow_up: Optional[str] = None
        self._capturing = False

    def feed(self, delta: str) -> str:
        """Return the part of the text safe to show now (may be empty)."""
        if self._capturing:
            self._held += delta
            return ""
        buf = self._held + delta
        idx = buf.find(self._marker)
        if idx != -1:
            self._capturing = True
            self._held = buf[idx + len(self._marker):]
            return buf[:idx].rstrip()
        # Hold the longest suffix of buf that is a prefix of the marker, and
        # the whitespace before it: the marker sits on its own line, and the
        # blank line above it must not reach the bubble if it turns out to be
        # the marker. Trailing whitespace is held in any case; it goes out
        # with the next delta or at finish().
        keep = 0
        for n in range(min(len(buf), len(self._marker) - 1), 0, -1):
            if self._marker.startswith(buf[-n:]):
                keep = n
                break
        while keep < len(buf) and buf[-keep - 1].isspace():
            keep += 1
        if keep:
            self._held = buf[-keep:]
            return buf[:-keep]
        self._held = ""
        return buf

    def finish(self) -> Tuple[str, Optional[str]]:
        """Flush: (remaining text to show, follow-up question or None)."""
        if self._capturing:
            follow_up = self._held.strip().splitlines()
            self._follow_up = follow_up[0].strip() if follow_up else None
            self._held = ""
            return "", self._follow_up or None
        rest, self._held = self._held, ""
        return rest, None


def split_follow_up(text: str) -> Tuple[str, Optional[str]]:
    """Non-streaming form: (answer without the marker line, follow-up)."""
    s = FollowUpSplitter()
    shown = s.feed(text or "")
    rest, follow_up = s.finish()
    return (shown + rest).rstrip(), follow_up


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------

def _company_href(company_id, slug: Optional[str]) -> str:
    # Mirrors Company.profile_path for callers that only hold the columns.
    if slug:
        return f"/companies/{company_id}-{slug}"
    return f"/companies/{company_id}"


def _rows(result: Any, *keys: str) -> List[Dict]:
    """The first list of dicts found under any of ``keys`` (or the result itself)."""
    if isinstance(result, list):
        return [r for r in result if isinstance(r, dict)]
    if not isinstance(result, dict):
        return []
    for k in keys:
        v = result.get(k)
        if isinstance(v, list):
            return [r for r in v if isinstance(r, dict)]
    return []


def _source(kind: str, title: str, url: Optional[str], date=None, subtitle: str = "") -> Optional[Dict]:
    title = (title or "").strip()
    if not title:
        return None
    return {
        "kind": kind,
        "title": title[:160],
        "url": url or None,
        "date": str(date)[:10] if date else None,
        "subtitle": (subtitle or "")[:120],
    }


def _document_sources(doc_ids: Iterable[int]) -> List[Dict]:
    """Rows for processed reports, with the file URL so the reader can open them."""
    ids = [i for i in {int(d) for d in doc_ids if d is not None}]
    if not ids:
        return []
    try:
        from core.models import Document
        docs = (Document.objects.filter(id__in=ids)
                .select_related('company')
                .only('id', 'title', 'document_date', 'file_url', 'document_type',
                      'company__name', 'company__slug'))
    except Exception:  # noqa: BLE001 — the panel is decoration, never a failure
        return []
    out = []
    for d in docs:
        url = d.file_url or (d.company.profile_path + "?tab=reports" if d.company_id else None)
        row = _source(
            "report", d.title or f"Document {d.id}", url,
            d.document_date, d.company.name if d.company_id else "",
        )
        if row:
            row["document_id"] = d.id
            out.append(row)
    return out


def extract_sources(tool_name: str, parameters: Dict, result: Any) -> List[Dict]:
    """
    The clickable sources behind one tool result. Empty for tools whose
    result is a computation rather than a document (market data, comparisons).
    """
    try:
        return _extract(tool_name, parameters or {}, result)
    except Exception:  # noqa: BLE001
        return []


def _extract(tool_name: str, parameters: Dict, result: Any) -> List[Dict]:
    if not isinstance(result, (dict, list)) or (isinstance(result, dict) and result.get("error")):
        return []
    out: List[Dict] = []

    # A person: the releases naming them, then the management rows.
    if tool_name == "people_search_person" and isinstance(result, dict):
        for r in (result.get("releases") or [])[:8]:
            row = _source("release", r.get("title"), r.get("url"), r.get("date"), r.get("company") or "")
            if row:
                out.append(row)
        for r in (result.get("roles") or [])[:4]:
            row = _source("company", f"{r.get('name')}, {r.get('title') or r.get('role_type')}",
                          r.get("url"), None, r.get("company") or "")
            if row:
                out.append(row)
        return out

    # News releases: every news tool returns rows with title/date/url.
    if "news" in tool_name:
        company_name = result.get("company") if isinstance(result, dict) else None
        for r in _rows(result, "news_releases", "results", "releases", "articles", "news")[:8]:
            url = r.get("url") or r.get("link")
            kind = "article" if "industry" in tool_name else "release"
            row = _source(kind, r.get("title"), url, r.get("date") or r.get("release_date") or r.get("published_date"),
                          r.get("company") or company_name or r.get("source") or "")
            if row:
                out.append(row)
        return out

    # Technical reports and document search: hits carry source.document_id.
    if tool_name in ("reports_vector_search", "search_documents", "get_document_context",
                     "insights_project_due_diligence", "reports_financials_search"):
        ids = []
        for r in _rows(result, "results", "passages", "sources", "evidence")[:12]:
            src = r.get("source") if isinstance(r.get("source"), dict) else r
            doc_id = src.get("document_id")
            if doc_id is not None:
                ids.append(doc_id)
        return _document_sources(ids)

    if tool_name in ("reports_get_content", "reports_search_technical", "reports_financials_list"):
        ids = []
        meta = result.get("metadata") if isinstance(result, dict) else None
        if isinstance(meta, dict) and meta.get("document_id") is not None:
            ids.append(meta["document_id"])
        for r in _rows(result, "reports", "results", "documents", "filings")[:12]:
            if r.get("document_id") is not None:
                ids.append(r["document_id"])
        return _document_sources(ids)

    # JMI indexes: the index pages and the members they list.
    if tool_name.startswith("indexes_"):
        if isinstance(result, dict):
            for r in _rows(result, "indexes")[:6]:
                row = _source("index", r.get("name", "JMI index"), r.get("url"), r.get("date"),
                              f"level {r.get('level')}" if r.get("level") is not None else "")
                if row:
                    out.append(row)
            for r in _rows(result, "members")[:6]:
                row = _source("index", r.get("name", "Company"), r.get("url"), r.get("member_since"),
                              f"{r.get('weight_pct', 0):.2f}% of {result.get('name', 'the index')}")
                if row:
                    out.append(row)
            if result.get("index_url") and result.get("index_name"):
                row = _source("index", result["index_name"], result["index_url"], result.get("as_of"), "benchmark")
                if row:
                    out.append(row)
            if result.get("url") and result.get("company") and result.get("in_index"):
                row = _source("index", result["company"], result["url"], None, result.get("ticker") or "")
                if row:
                    out.append(row)
        return out

    # Insiders: the company's insider tab.
    if tool_name.startswith("insiders_"):
        if isinstance(result, dict) and isinstance(result.get("company"), dict):
            c = result["company"]
            row = _source("insiders", f"{c.get('name', 'Company')} insider filings (SEDI)", c.get("url"),
                          None, f"{c.get('ticker', '')} {c.get('exchange', '')}".strip())
            if row:
                out.append(row)
        for key in ("net_buyers", "net_sellers", "cluster_buys", "companies"):
            for r in _rows(result, key)[:5]:
                row = _source("insiders", f"{r.get('company', 'Company')} insider filings (SEDI)", r.get("url"),
                              r.get("last_trade"), r.get("ticker") or "")
                if row:
                    out.append(row)
        return out

    # Guides: the platform's own pages.
    if tool_name.startswith("guides_"):
        for r in _rows(result, "results", "guides")[:6]:
            url = r.get("url") or (f"/guides/{r['slug']}" if r.get("slug") else None)
            row = _source("guide", r.get("title") or r.get("heading") or r.get("slug"), url, None, "Guide")
            if row:
                out.append(row)
        if isinstance(result, dict) and result.get("slug") and result.get("title") and not out:
            row = _source("guide", result["title"], f"/guides/{result['slug']}", None, "Guide")
            if row:
                out.append(row)
        return out

    # Glossary: the term page.
    if tool_name.startswith("glossary_"):
        for r in _rows(result, "results", "terms")[:6]:
            term = r.get("term")
            if not term:
                continue
            category = (r.get("category") or "").strip().lower()
            url = f"/glossary/category/{category}" if category else "/glossary"
            row = _source("glossary", term, url, None, (r.get("definition") or "")[:100])
            if row:
                out.append(row)
        return out

    # Company lookups: the profile page.
    if tool_name in ("mining_get_company_details", "mining_list_companies",
                     "mining_find_companies_by_description"):
        for r in ([result] if isinstance(result, dict) and result.get("name") else _rows(result, "companies", "results"))[:6]:
            cid = r.get("id") or r.get("company_id")
            if cid is None:
                continue
            row = _source("company", r.get("name") or r.get("company_name") or "Company",
                          r.get("url") or _company_href(cid, r.get("slug")), None,
                          f"{r.get('ticker_symbol') or r.get('ticker') or ''} {r.get('exchange') or ''}".strip())
            if row:
                out.append(row)
        return out

    # Generic: any row with a url and a title.
    for r in _rows(result, "results", "items", "rows")[:6]:
        if r.get("url") and (r.get("title") or r.get("name")):
            row = _source("link", r.get("title") or r.get("name"), r["url"], r.get("date"), "")
            if row:
                out.append(row)
    return out


def merge_sources(groups: Iterable[Iterable[Dict]], limit: int = 24) -> List[Dict]:
    """Flatten and de-duplicate (by url, else title) keeping first-seen order."""
    seen = set()
    out: List[Dict] = []
    for group in groups:
        for s in group or []:
            key = (s.get("url") or "").rstrip("/") or s.get("title", "").lower()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(s)
            if len(out) >= limit:
                return out
    return out
