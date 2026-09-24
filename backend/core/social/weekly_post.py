"""Compose the weekly X post from a WeeklyIndustryReport's data_snapshot.

Kept separate from the client so it can be previewed (management command
--dry-run) and unit-tested without touching the network. Everything is
conditional on the data being present: a week with no financings still
produces a valid post, just a shorter one.
"""
from datetime import date

SITE = "https://juniorminingintelligence.com"
MAX_POST_CHARS = 280


def report_url(week_ending: date) -> str:
    return f"{SITE}/reports/weekly/{week_ending.isoformat()}"


def _money(amount) -> str:
    """Financing amounts are in the round's own currency, which for the
    TSX/TSXV/CSE listings that make up the table is Canadian dollars."""
    try:
        n = float(amount or 0)
    except (TypeError, ValueError):
        return ""
    if n >= 1_000_000_000:
        return f"C${n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"C${n / 1_000_000:.0f}M"
    if n >= 1_000:
        return f"C${n / 1_000:.0f}K"
    return ""


def _week_label(week_ending: date) -> str:
    # "Sep 11" — no year; the post is dated by X itself. Built by hand
    # because strftime's no-padding flag differs between platforms.
    return f"{week_ending.strftime('%b')} {week_ending.day}"


def _top_commodity(financings: dict) -> str:
    rows = financings.get("by_commodity") or []
    rows = [r for r in rows if r.get("commodity") and r.get("commodity") != "unknown"]
    if not rows:
        return ""
    top = max(rows, key=lambda r: (float(r.get("amount_usd") or 0), int(r.get("count") or 0)))
    return str(top["commodity"]).lower()


def _gold_move(metals: list) -> str:
    # The snapshot keys metals by MetalPrice code ("XAU") with a label ("Gold").
    for m in metals or []:
        code = str(m.get("metal", "")).lower()
        label = str(m.get("label", "")).lower()
        if code in ("xau", "gold") or label == "gold":
            if m.get("wow_change_pct") is None:
                continue
            pct = float(m["wow_change_pct"])
            sign = "+" if pct >= 0 else ""
            return f"spot gold {sign}{pct:.1f}% on the week"
    return ""


def linkedin_commentary(week_ending: date, snapshot: dict) -> str:
    """The X text without the trailing link: on LinkedIn the article card
    carries the link, and a raw URL in the commentary would show twice."""
    text = compose_weekly_post(week_ending, snapshot)
    marker = " Full report: "
    return text.split(marker)[0] if marker in text else text


def linkedin_article(report) -> dict:
    """Title, description and URL for the article card."""
    wk = report.week_ending
    title = f"Weekly Mining Industry Report: week ending {wk.strftime('%B')} {wk.day}, {wk.year}"
    summary = (report.executive_summary or "").strip()
    if not summary or summary.startswith("("):
        summary = ("Top movers with catalysts, new NI 43-101 reports, financings, "
                   "metal price changes and emerging themes across the juniors.")
    if len(summary) > 250:
        cut = summary[:249]
        summary = cut[: cut.rfind(" ")] + "…"
    return {"title": title, "description": summary, "url": report_url(wk)}


def compose_weekly_post(week_ending: date, snapshot: dict) -> str:
    """One post, under 280 characters, ending with the report link."""
    snapshot = snapshot or {}
    financings = snapshot.get("financings") or {}
    count = int(financings.get("count") or 0)
    total = _money(financings.get("total_amount_usd"))
    commodity = _top_commodity(financings)
    gold = _gold_move(snapshot.get("metals") or [])

    insiders = snapshot.get("insider_activity") or {}
    buyers = insiders.get("buyers") or []
    insider_clause = ""
    if buyers:
        top = buyers[0]
        # The full count, not the length of the top-8 list.
        n = int(insiders.get("buyer_count") or len(buyers))
        insider_clause = (
            f"insiders net buyers at {n} compan{'y' if n == 1 else 'ies'}"
            + (f", {top['ticker']} led" if top.get("ticker") else "")
        )

    parts = []
    if count:
        raised = f", {total} raised" if total else ""
        led = f", {commodity} led" if commodity else ""
        parts.append(f"{count} financing{'s' if count != 1 else ''}{raised}{led}")
    if insider_clause:
        parts.append(insider_clause)
    if gold:
        parts.append(gold)

    week = _week_label(week_ending)
    lead = f"Junior mining week ending {week}"
    body = f"{lead}: {'; '.join(parts)}." if parts else f"{lead}."
    text = f"{body} Full report: {report_url(week_ending)}"

    # X counts any URL as 23 characters; the real one is longer, so measure
    # the visible text with the link normalised before trimming.
    def visible_len(s: str) -> int:
        return len(s) - len(report_url(week_ending)) + 23

    if visible_len(text) > MAX_POST_CHARS:
        # Drop the insider clause first, then gold, then the commodity.
        if insider_clause and len(parts) > 1:
            return compose_weekly_post(week_ending, {**snapshot, "insider_activity": {}})
        if gold and len(parts) > 1:
            return compose_weekly_post(week_ending, {**snapshot, "metals": []})
        text = f"{lead}. Full report: {report_url(week_ending)}"
    return text
