"""Company-specific Stockhouse Bullboard snippets for a weekly report.

Shared by the `bullboard_snippets` management command and the superuser
dashboard endpoint. Nothing here posts anywhere: Stockhouse has no API, and
its community policy bans identical content across boards and off-site links
that are not specific to the board, both with account suspension. What the
policy allows is a fact about that company with an honestly described link,
so this produces one such paragraph per featured company for a person to
paste selectively.

Amounts are shown as C$ for TSX, TSXV and CSE listings: the Financing
`amount_raised_usd` column holds the financing's own currency despite its
name (see the model), and those exchanges report in Canadian dollars.
"""
import re
from datetime import date

from core.models import Company

SITE = "https://juniorminingintelligence.com"
BULLBOARD = "https://stockhouse.com/companies/bullboard?symbol="
CEOCA = "https://ceo.ca/"

# Stockhouse prefixes symbols by exchange: V.ABC (TSXV), T.ABC (TSX),
# C.ABC (CSE). US listings are bare. OTC and others have no reliable form.
PREFIX = {"tsxv": "V.", "tsx": "T.", "cse": "C.", "nyse": "", "nyse_american": "", "nasdaq": ""}
SUFFIX = {"tsxv": (".V",), "tsx": (".TO",), "cse": (".CN", ".C")}
CANADIAN = {"tsxv", "tsx", "cse"}

STUDY = {"pea": "PEA", "pfs": "pre-feasibility study", "prefeasibility": "pre-feasibility study",
         "fs": "feasibility study", "feasibility": "feasibility study", "dfs": "definitive feasibility study"}


def money(v, prefix: str = "$") -> str:
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        return ""
    if n >= 1_000_000_000:
        return f"{prefix}{n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"{prefix}{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{prefix}{n / 1_000:.0f}K"
    return ""


def clean_title(t: str) -> str:
    """Strip scraper leftovers such as a trailing 'Read →' or 'Read more'."""
    t = (t or "").strip()
    t = re.sub(r"\s*(Read\s*(more|→|»)?|→|»)\s*$", "", t, flags=re.I).strip()
    # A date glued to the end of the headline ("...SamplingSeptember 10, 2026").
    t = re.sub(
        r"\s*(January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+\d{1,2},?\s*\d{4}\s*$",
        "",
        t,
    ).strip()
    return t.rstrip(" -–—")


def short_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
        return f"{d.strftime('%b')} {d.day}"
    except (TypeError, ValueError):
        return iso or ""


def bare_ticker(company) -> str:
    """Ticker without an exchange suffix such as .V or .TO."""
    ticker = (company.ticker_symbol or "").strip().upper()
    ex = (company.exchange or "").strip().lower()
    for suf in SUFFIX.get(ex, ()):
        if ticker.endswith(suf) and len(ticker) > len(suf):
            ticker = ticker[: -len(suf)]
    return ticker


def stockhouse_symbol(company) -> str:
    ticker = bare_ticker(company)
    ex = (company.exchange or "").strip().lower()
    if not ticker or ex not in PREFIX:
        return ""
    return f"{PREFIX[ex]}{ticker}"


def profile_url(company) -> str:
    slug = (company.slug or "").strip()
    return f"{SITE}/companies/{company.id}-{slug}" if slug else f"{SITE}/companies/{company.id}"


def currency_prefix(company) -> str:
    return "C$" if (company.exchange or "").strip().lower() in CANADIAN else "$"


def build_bullboard_snippets(report, limit: int = 15, site: str = "stockhouse") -> str:
    """Markdown: a heading, guidance line, then one section per company.

    `site` is "stockhouse" or "ceoca". The ceo.ca form tags the bare $TICKER,
    names the company's channel, and carries no link: its house rules suspend
    (3 days to permanent) for promoting an outside site with a competing
    offering, and penalise tagging a second ticker in a post.
    """
    ceoca = site == "ceoca"
    label = "CEO.CA snippets" if ceoca else "Bullboard snippets"
    snap = report.data_snapshot or {}
    wk = report.week_ending
    week_label = f"week ending {wk.strftime('%b')} {wk.day}"
    report_link = f"{SITE}/reports/weekly/{wk.isoformat()}"

    # Facts per company, in the order they are gathered (financing, report,
    # move); each is a phrase completing "{Company} ...". Amounts are filled
    # in after the company is known, so the currency prefix can be right.
    facts: dict[int, list] = {}

    def add(cid, text):
        if cid:
            facts.setdefault(int(cid), []).append(text)

    for f in (snap.get("financings") or {}).get("items") or []:
        kind = (f.get("financing_type") or "financing").replace("_", " ")
        status = (f.get("status") or "").replace("_", " ")
        verb = "closed" if status in ("closed", "completed") else "announced"
        amt = f.get("amount_raised_usd")
        when = f" on {short_date(f['announced_date'])}" if f.get("announced_date") else ""
        agent = f" (lead agent {f['lead_agent']})" if f.get("lead_agent") else ""
        # Deferred amount: a callable taking the currency prefix.
        add(f.get("company_id"),
            lambda cur, verb=verb, kind=kind, amt=amt, when=when, agent=agent:
                f"{verb} a {kind}" + (f" of about {money(amt, cur)}" if money(amt, cur) else "") + when + agent)

    for t in snap.get("technical_reports") or []:
        proj = t.get("project_name") or "its project"
        kind = (t.get("document_type") or "technical report").replace("_", " ")
        piece = f"filed a new {kind} for {proj}"
        for e in t.get("economics") or []:
            bits = []
            st = STUDY.get(str(e.get("study_type") or "").lower(), e.get("study_type"))
            if e.get("irr_percent") is not None:
                bits.append(f"IRR {e['irr_percent']}%")
            if e.get("aisc_per_oz") is not None:
                bits.append(f"AISC US${e['aisc_per_oz']}/oz")
            if e.get("mine_life_years") is not None:
                bits.append(f"{e['mine_life_years']}-year mine life")
            if e.get("initial_capex_usd_millions") is not None:
                cur = "C$" if e.get("currency") == "CAD" else "US$"
                bits.append(f"initial capex {cur}{e['initial_capex_usd_millions']}M")
            if bits:
                piece += f"; the {st} shows {', '.join(bits)}"
        add(t.get("company_id"), piece)

    for m in (snap.get("stock_movers") or [])[:20]:
        pct = m.get("weekly_return_pct")
        if pct is None:
            continue
        sign = "+" if pct >= 0 else ""
        add(m.get("company_id"),
            f"moved {sign}{pct:.1f}% on the week ({short_date(m.get('start_date'))} to {short_date(m.get('end_date'))})")

    # Headlines, deduplicated: the scraper can store one release twice.
    headlines: dict[int, list] = {}
    for r in snap.get("material_releases") or []:
        title = clean_title(r.get("title"))
        cid = r.get("company_id")
        if not title or not cid:
            continue
        seen = headlines.setdefault(int(cid), [])
        if title.lower() not in [h.lower() for h, _ in seen]:
            seen.append((title, short_date(r.get("release_date"))))
    for cid in headlines:
        facts.setdefault(cid, [])

    if not facts:
        return f"# {label}, {week_label}\n\nNo featured companies in this week's snapshot."

    ranked = sorted(facts.items(), key=lambda kv: (-len(kv[1]), -len(headlines.get(kv[0], [])), kv[0]))[:limit]
    companies = Company.objects.in_bulk([cid for cid, _ in ranked])

    guidance = (
        "Post only in that company's own channel, only where it genuinely had news, and join the "
        "conversation rather than dropping the same line everywhere. No links to our site and no "
        "second $TICKER in a post: both are suspension offences under the CEO.CA house rules."
        if ceoca else
        "Post only where the company genuinely had news; one board per company; never the same text twice."
    )
    lines = [f"# {label}, {week_label} (report: {report_link})", "", guidance, ""]
    for cid, items in ranked:
        c = companies.get(cid)
        if not c:
            continue
        cur = currency_prefix(c)
        rendered = [i(cur) if callable(i) else i for i in items]
        if ceoca:
            sym = bare_ticker(c)
            board = f"{CEOCA}{sym.lower()}" if sym else "(no ticker on file; search the channel by name)"
        else:
            sym = stockhouse_symbol(c)
            board = f"{BULLBOARD}{sym}" if sym else "(no Stockhouse symbol on file; search the board by name)"
        tag = f"${sym}" if sym else c.name
        heads = headlines.get(cid, [])[:2]
        head_text = "; ".join(f"\"{h}\" ({d})" for h, d in heads)
        if rendered:
            body = f"{c.name} {rendered[0]}"
            if len(rendered) > 1:
                body += ", and " + rendered[1]
            body += "."
            if head_text:
                body += f" Headlines: {head_text}."
        else:
            body = f"{c.name} headlines: {head_text}."
        if ceoca:
            snippet = f"{tag} {week_label}: {body}"
        else:
            snippet = (
                f"{tag} {week_label}: {body} Our profile has its projects, financing history, "
                f"resource estimates and news in one place: {profile_url(c)}\n"
                f"Disclosure: I run Junior Mining Intelligence, the site linked above."
            )
        lines += [f"## {c.name}", f"{'Channel' if ceoca else 'Board'}: {board}", "", snippet, ""]
    return "\n".join(lines)
