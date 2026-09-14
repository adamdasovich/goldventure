"""A Reddit text post for the week, built from the weekly report snapshot.

Posts nothing. Reddit's API needs manual pre-approval and treats an account
whose posts are all its own links as spam, so the weekly summary is written
for a person to paste as a self (text) post, with the data in the body so it
is useful without a click and the report link left for a comment.
"""
from datetime import date

from core.models import Company
from core.social.bullboard import CANADIAN, clean_title, money, short_date

SITE = "https://juniorminingintelligence.com"


def _pct(v) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return ""
    return f"{'+' if n >= 0 else ''}{n:.1f}%"


def _ticker_tag(ticker: str, exchange: str) -> str:
    t = (ticker or "").strip().upper()
    ex = (exchange or "").strip().lower()
    if not t:
        return ""
    for suf in (".V", ".TO", ".CN", ".C"):
        if t.endswith(suf) and len(t) > len(suf):
            t = t[: -len(suf)]
    label = {"tsxv": "TSXV", "tsx": "TSX", "cse": "CSE", "nyse_american": "NYSE American",
             "nyse": "NYSE", "nasdaq": "NASDAQ"}.get(ex, "")
    return f"{label}: {t}" if label else t


def build_reddit_post(report) -> dict:
    """Return {'title', 'body', 'comment'} in Reddit markdown."""
    snap = report.data_snapshot or {}
    wk: date = report.week_ending
    week = f"{wk.strftime('%b')} {wk.day}"
    fin = snap.get("financings") or {}
    items = fin.get("items") or []
    movers = snap.get("stock_movers") or []
    reports = snap.get("technical_reports") or []
    metals = snap.get("metals") or []

    # Exchange per company, for the currency prefix and ticker tags.
    ids = {int(i["company_id"]) for i in items if i.get("company_id")}
    ids |= {int(r["company_id"]) for r in reports if r.get("company_id")}
    companies = Company.objects.in_bulk(ids) if ids else {}

    def cur(cid) -> str:
        c = companies.get(int(cid)) if cid else None
        return "C$" if c and (c.exchange or "").lower() in CANADIAN else "$"

    # ---- title
    count = int(fin.get("count") or len(items))
    total = money(fin.get("total_amount_usd"), "C$")
    gold = next((m for m in metals if str(m.get("metal", "")).upper() in ("XAU", "GOLD")), None)
    bits = []
    if count:
        bits.append(f"{count} financing{'s' if count != 1 else ''}" + (f", {total} raised" if total else ""))
    if gold and gold.get("wow_change_pct") is not None:
        bits.append(f"gold {_pct(gold['wow_change_pct'])}")
    title = f"Junior mining week ending {week}" + (f": {', '.join(bits)}" if bits else "")

    # ---- body
    out = []
    out.append(f"Weekly roundup of the Canadian junior mining space for the week ending {week}. "
               "Numbers come from company news releases and exchange data; corrections welcome.")
    out.append("")

    if metals:
        out.append("**Metals (week over week)**")
        out.append("")
        out.append("| Metal | Close | Week |")
        out.append("|---|---|---|")
        for m in metals:
            try:
                price = float(m.get("end_price"))
                shown = f"US${price:,.0f}" if price >= 100 else f"US${price:,.2f}"
            except (TypeError, ValueError):
                shown = str(m.get("end_price") or "—")
            unit = (m.get("unit") or "").replace("USD/", "").lstrip("/")
            out.append(f"| {m.get('label') or m.get('metal')} | {shown}{'/' + unit if unit else ''} | {_pct(m.get('wow_change_pct'))} |")
        out.append("")

    if items:
        out.append(f"**Financings announced ({count})**")
        out.append("")
        out.append("| Company | Type | Amount | Announced |")
        out.append("|---|---|---|---|")
        for i in sorted(items, key=lambda x: -float(x.get("amount_raised_usd") or 0))[:15]:
            c = companies.get(int(i["company_id"])) if i.get("company_id") else None
            tag = _ticker_tag(i.get("ticker") or (c.ticker_symbol if c else ""), c.exchange if c else "")
            name = f"{i.get('company_name') or (c.name if c else '')}" + (f" ({tag})" if tag else "")
            kind = (i.get("financing_type") or "").replace("_", " ")
            out.append(f"| {name} | {kind} | {money(i.get('amount_raised_usd'), cur(i.get('company_id'))) or '—'} | {short_date(i.get('announced_date'))} |")
        out.append("")

    ups = [m for m in movers if (m.get("weekly_return_pct") or 0) > 0][:5]
    downs = sorted([m for m in movers if (m.get("weekly_return_pct") or 0) < 0], key=lambda m: m["weekly_return_pct"])[:5]
    if ups or downs:
        out.append("**Biggest moves**")
        out.append("")
        for label, rows in (("Up", ups), ("Down", downs)):
            if rows:
                out.append(f"*{label}:* " + "; ".join(
                    f"{m.get('company_name')} ({_ticker_tag(m.get('ticker'), m.get('exchange'))}) {_pct(m.get('weekly_return_pct'))}"
                    for m in rows))
                out.append("")

    if reports:
        out.append("**New technical reports**")
        out.append("")
        for r in reports[:8]:
            proj = r.get("project_name") or "project"
            kind = (r.get("document_type") or "technical report").replace("_", " ")
            line = f"- {r.get('company_name')}: {kind} for {proj}"
            for e in r.get("economics") or []:
                econ = []
                if e.get("irr_percent") is not None:
                    econ.append(f"IRR {e['irr_percent']}%")
                if e.get("aisc_per_oz") is not None:
                    econ.append(f"AISC US${e['aisc_per_oz']}/oz")
                if e.get("mine_life_years") is not None:
                    econ.append(f"{e['mine_life_years']}-yr mine life")
                if econ:
                    line += f" ({', '.join(econ)})"
            out.append(line)
        out.append("")

    releases = snap.get("material_releases") or []
    if releases:
        out.append("**Other material releases**")
        out.append("")
        seen = set()
        n = 0
        for r in releases:
            t = clean_title(r.get("title"))
            key = (r.get("company_id"), t.lower())
            if not t or key in seen:
                continue
            seen.add(key)
            out.append(f"- {r.get('company_name')}: {t}")
            n += 1
            if n >= 10:
                break
        out.append("")

    out.append("Full report with sources is linked in the comments. "
               "Disclosure: I run Junior Mining Intelligence, the site that compiles this. Not investment advice.")

    comment = (f"Full report, with sources for every line: {SITE}/reports/weekly/{wk.isoformat()}\n\n"
               f"Financing roundup: {SITE}/reports/financings/{wk.isoformat()}")
    return {"title": title, "body": "\n".join(out), "comment": comment}
