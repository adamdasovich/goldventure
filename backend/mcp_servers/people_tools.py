"""
People tools for Ask Socrates: one person, every trace of them on the platform.

A question about a person ("how many financings has David Harquail been
involved with", "where does Mark Wellings sit on a board") is answered from
four stores at once, so a miss in one is not a miss on the platform:

- the management table (``CompanyPerson``: officers, directors, advisors as
  read from company websites, displayed rows only);
- the SEDI insider filings (``InsiderFiling``, matched word by word so
  "David Harquail" finds SEDI's "Harquail, David");
- the news releases that name the person, in the title or the full text
  (Postgres), with the financing each release belongs to where the
  release was flagged and recorded;
- the news RAG (the ``news_chunks`` vector collection through the hybrid
  retriever) for the passages that mention them.

On 2026-10-14 Socrates answered that question with "no SEDI insider filings
turn up, so no record of financings he's been involved with here" when
eleven releases named him, three of them Gold Terra financings with his name
in the title. The only person-keyed tool was the insider name search, and
its substring match could not see "Harquail, David".
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from django.db.models import Count, Q

from .base import BaseMCPServer

# Words of a name that carry no identity. "David Harquail" is two tokens;
# "Mr. David Harquail" or "David Harquail, P.Geo." should match the same rows.
_NAME_NOISE = frozenset({
    "mr", "mrs", "ms", "dr", "prof", "sir", "jr", "sr", "ii", "iii",
    "p.geo", "pgeo", "p.eng", "peng", "cpa", "ca", "mba", "phd", "cfa",
})


def name_tokens(name: str) -> List[str]:
    """The identifying words of a name, lower-cased, two letters or more."""
    tokens = []
    for raw in re.split(r"[\s,;]+", (name or "").strip()):
        tok = raw.strip(".'\"()").lower()
        if len(tok) >= 2 and tok not in _NAME_NOISE:
            tokens.append(tok)
    return tokens


def name_q(field: str, tokens: List[str]) -> Q:
    """Every token as a whole word in ``field``, in any order.

    Whole words, so "Dan" does not find "Daniel" or "Jordan"; any order, so
    "David Harquail" finds SEDI's "Harquail, David" and a release's
    "David Harquail". Postgres regex: \\m and \\M are word boundaries.
    """
    q = Q()
    for tok in tokens:
        q &= Q(**{f"{field}__iregex": r"\m" + re.escape(tok) + r"\M"})
    return q


class PeopleToolsServer(BaseMCPServer):
    """People search across management, insiders, releases and the news RAG."""

    def __init__(self, company_id: int = None, user=None):
        self.company_id = company_id
        self.user = user
        super().__init__()

    def _register_tools(self):
        self.register_tool(
            "people_search_person",
            "Everything the platform holds on one named person: the companies whose "
            "management or board list them, their SEDI insider filings, every news "
            "release that names them (with the financing each release belongs to), "
            "and the news passages that mention them. Use for any question about a "
            "person: an investor, director, officer, geologist, shareholder. Run it "
            "before saying there is no record of someone.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string",
                             "description": "The person's name in any order (David Harquail or Harquail, David)"},
                    "limit": {"type": "integer",
                              "description": "Releases to return (default 25, max 100)"},
                },
                "required": ["name"],
            },
            self._search_person,
        )

    # ------------------------------------------------------------------ tool
    def _search_person(self, name: str, limit: int = 25) -> Dict[str, Any]:
        tokens = name_tokens(name)
        if not tokens:
            return {"found": False, "error": "Give at least one word of the name"}
        limit = max(1, min(int(limit or 25), 100))

        roles = self._roles(tokens)
        insider = self._insider(tokens)
        releases, releases_total = self._releases(tokens, limit)
        financings = self._financings(releases)
        passages = self._passages(" ".join(tokens))

        found = bool(roles or insider["filings"] or releases_total or passages)
        result: Dict[str, Any] = {
            "found": found,
            "query": name,
            "roles": roles,
            "insider": insider,
            "releases_total": releases_total,
            "releases": releases,
            "financings": financings,
            "news_passages": passages,
        }
        if not found:
            result["message"] = (
                f"Nothing on the platform names '{name}': not the management table, "
                "the SEDI filings, the news releases or the news index. The person "
                "may be at an issuer the platform does not cover, or spelled differently."
            )
        return result

    # --------------------------------------------------------------- stores
    @staticmethod
    def _company_bits(c) -> Dict[str, Any]:
        return {
            "company_id": c.id,
            "company": c.name,
            "ticker": c.ticker_symbol,
            "exchange": c.exchange,
            "url": f"/companies/{c.id}-{c.slug}",
        }

    def _roles(self, tokens: List[str]) -> List[Dict[str, Any]]:
        """Displayed management rows (verified by the extractor and still on
        the company's site) across every company."""
        from core.models import CompanyPerson

        rows = (CompanyPerson.objects
                .filter(name_q("full_name", tokens), is_current=True, last_seen_at__isnull=False)
                .select_related("company")
                .order_by("company__name", "display_order"))
        out = []
        for p in rows:
            out.append({
                **self._company_bits(p.company),
                "name": p.full_name,
                "title": p.title,
                "role_type": p.get_role_type_display(),
                "is_director": p.is_director,
                "url": f"/companies/{p.company.id}-{p.company.slug}?tab=management",
            })
        return out

    def _insider(self, tokens: List[str]) -> Dict[str, Any]:
        from core.models import InsiderFiling

        qs = InsiderFiling.objects.filter(name_q("insider_name", tokens)).select_related("company")
        by_company = (qs.order_by()
                      .values("company_id", "company__name", "company__ticker_symbol", "company__slug")
                      .annotate(filings=Count("id"),
                                buys=Count("id", filter=Q(category="open_market", amount__gt=0)),
                                sells=Count("id", filter=Q(category="open_market", amount__lt=0)),
                                placements=Count("id", filter=Q(category="private")))
                      .order_by("-filings"))
        latest = list(qs.order_by("-transaction_date", "-tmx_transaction_id")[:10])
        return {
            "filings": qs.count(),
            "companies": [{
                "company_id": r["company_id"], "company": r["company__name"],
                "ticker": r["company__ticker_symbol"], "filings": r["filings"],
                "open_market_buys": r["buys"], "open_market_sells": r["sells"],
                "placement_filings": r["placements"],
                "url": f"/companies/{r['company_id']}-{r['company__slug']}?tab=insiders",
            } for r in by_company[:25]],
            "latest": [{
                "company": f.company.name, "ticker": f.company.ticker_symbol,
                "insider": f.insider_name, "relationship": f.relationship,
                "date": f.transaction_date.isoformat(),
                "transaction": f.transaction_type, "category": f.category,
                "amount": float(f.amount), "unit_price": float(f.unit_price) if f.unit_price is not None else None,
                "security": f.security_designation,
            } for f in latest],
        }

    def _releases(self, tokens: List[str], limit: int):
        """Releases naming the person in the title or body, newest first, with
        the financing the release belongs to where one is on file."""
        from core.models import NewsRelease

        qs = (NewsRelease.objects
              .filter(name_q("title", tokens) | name_q("full_text", tokens))
              .select_related("company", "financing_flag", "financing_flag__created_financing"))
        total = qs.count()
        out = []
        for nr in qs.order_by("-release_date", "-id")[:limit]:
            in_title = all(re.search(r"\b" + re.escape(t) + r"\b", nr.title or "", re.I) for t in tokens)
            row = {
                **self._company_bits(nr.company),
                "title": nr.title,
                "date": nr.release_date.isoformat() if nr.release_date else None,
                "url": nr.url,
                "type": nr.get_release_type_display() if nr.release_type else None,
                "named_in": "title" if in_title else "text",
                "summary": (nr.summary or "")[:400],
            }
            fin = self._release_financing(nr)
            if fin:
                row["financing"] = fin
            out.append(row)
        return out, total

    @staticmethod
    def _release_financing(nr) -> Optional[Dict[str, Any]]:
        """The Financing a flagged release announced, upsized or closed."""
        flag = getattr(nr, "financing_flag", None)
        if flag is None:
            return None
        fin = flag.created_financing
        kind = "announced"
        if fin is None:
            amendment = flag.amendments.select_related("financing").order_by("-effective_date").first()
            if amendment is not None:
                fin, kind = amendment.financing, amendment.kind
        if fin is None:
            fin = flag.closed_financings.first()
            kind = "closed" if fin is not None else kind
        if fin is None:
            return {"flag_status": flag.get_status_display(), "financing_id": None}
        return {
            "financing_id": fin.id,
            "this_release": kind,
            "type": fin.get_financing_type_display(),
            "status": fin.get_status_display(),
            "amount": float(fin.amount_raised_usd) if fin.amount_raised_usd is not None else None,
            "original_amount": float(fin.original_amount) if fin.original_amount is not None else None,
            "announced_date": fin.announced_date.isoformat() if fin.announced_date else None,
            "closing_date": fin.closing_date.isoformat() if fin.closing_date else None,
            "price_per_share": float(fin.price_per_share) if fin.price_per_share is not None else None,
            "is_life": bool(getattr(fin, "is_life", False)),
        }

    @staticmethod
    def _financings(releases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """The distinct financings behind the releases, one row each, so the
        count of rounds is the count of this list and not of the releases
        (an announcement, an upsize and a close are three releases of one
        round)."""
        seen: Dict[int, Dict[str, Any]] = {}
        for r in releases:
            fin = r.get("financing")
            if not fin or fin.get("financing_id") is None:
                continue
            fid = fin["financing_id"]
            if fid not in seen:
                seen[fid] = {
                    "financing_id": fid,
                    "company": r["company"], "ticker": r["ticker"],
                    "type": fin["type"], "status": fin["status"],
                    "amount": fin["amount"], "original_amount": fin["original_amount"],
                    "announced_date": fin["announced_date"], "closing_date": fin["closing_date"],
                    "price_per_share": fin["price_per_share"], "is_life": fin["is_life"],
                    "releases": [],
                }
            seen[fid]["releases"].append({"date": r["date"], "title": r["title"], "this_release": fin["this_release"]})
        return sorted(seen.values(), key=lambda f: f["announced_date"] or "", reverse=True)

    @staticmethod
    def _passages(query: str, n: int = 5) -> List[Dict[str, Any]]:
        """News passages mentioning the person from the hybrid retriever
        (Chroma vectors + BM25, cross-encoder re-ranked). A retriever outage
        costs the passages, not the answer."""
        try:
            from .rag_utils import get_rag_manager
            hits = get_rag_manager().search_news(query, n_results=n) or []
        except Exception:
            return []
        out = []
        for h in hits:
            if h.get("below_threshold"):
                continue
            meta = h.get("metadata") or {}
            out.append({
                "text": (h.get("text") or "")[:600],
                "title": h.get("title") or meta.get("title", ""),
                "company": h.get("company") or meta.get("company", ""),
                "date": h.get("date") or meta.get("date", ""),
                "url": meta.get("url", ""),
            })
        return out
