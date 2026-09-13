"""Company-specific Bullboard snippets for the companies that featured in a
weekly industry report.

    python manage.py bullboard_snippets                    # latest completed week
    python manage.py bullboard_snippets --week 2026-09-11 --limit 12
    python manage.py bullboard_snippets --out /tmp/bullboards.md

Nothing is posted anywhere. This prints, for each featured company, the
Stockhouse Bullboard URL for its ticker and a short paragraph about that
company's own news that week, with a link to its profile and a disclosure
line. A person picks the ones worth posting and pastes them by hand.

That is deliberate. Stockhouse's community policy bans the same content
posted across boards and off-site links that are not specific to the board
they sit on; both carry account suspension. A per-company fact with an
accurately described link is what the policy allows. Keep it to a handful a
week, and only where the company genuinely had news.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.models import Company, WeeklyIndustryReport

SITE = "https://juniorminingintelligence.com"
BULLBOARD = "https://stockhouse.com/companies/bullboard?symbol="

# Stockhouse prefixes its symbols by exchange: V.ABC (TSXV), T.ABC (TSX),
# C.ABC (CSE). US listings are bare. OTC and others have no reliable form,
# so those companies get no URL and the person looks the board up.
PREFIX = {"tsxv": "V.", "tsx": "T.", "cse": "C.", "nyse": "", "nyse_american": "", "nasdaq": ""}
SUFFIX = {"tsxv": (".V",), "tsx": (".TO",), "cse": (".CN", ".C")}

STUDY = {"pea": "PEA", "pfs": "pre-feasibility study", "prefeasibility": "pre-feasibility study",
         "fs": "feasibility study", "feasibility": "feasibility study", "dfs": "definitive feasibility study"}


def _money(v) -> str:
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        return ""
    if n >= 1_000_000_000:
        return f"${n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"${n / 1_000:.0f}K"
    return ""


def _clean_title(t: str) -> str:
    """Strip scraper leftovers such as a trailing 'Read →' or 'Read more'."""
    import re
    t = (t or "").strip()
    t = re.sub(r"\s*(Read\s*(more|→|»)?|→|»)\s*$", "", t, flags=re.I).strip()
    return t.rstrip(" -–—")


def _d(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
        return f"{d.strftime('%b')} {d.day}"
    except (TypeError, ValueError):
        return iso or ""


def stockhouse_symbol(company) -> str:
    ticker = (company.ticker_symbol or "").strip().upper()
    ex = (company.exchange or "").strip().lower()
    if not ticker or ex not in PREFIX:
        return ""
    for suf in SUFFIX.get(ex, ()):
        if ticker.endswith(suf) and len(ticker) > len(suf):
            ticker = ticker[: -len(suf)]
    return f"{PREFIX[ex]}{ticker}"


def profile_url(company) -> str:
    slug = (company.slug or "").strip()
    return f"{SITE}/companies/{company.id}-{slug}" if slug else f"{SITE}/companies/{company.id}"


class Command(BaseCommand):
    help = "Print per-company Bullboard snippets for a week's featured companies. Posts nothing."

    def add_arguments(self, parser):
        parser.add_argument("--week", help="week_ending as YYYY-MM-DD; default: latest completed")
        parser.add_argument("--limit", type=int, default=15, help="max companies (default 15)")
        parser.add_argument("--out", help="also write the snippets to this file")

    def handle(self, *args, **opts):
        if opts["week"]:
            try:
                wk = date.fromisoformat(opts["week"])
            except ValueError:
                raise CommandError("--week must be YYYY-MM-DD")
            report = WeeklyIndustryReport.objects.filter(week_ending=wk, status="completed").first()
        else:
            report = WeeklyIndustryReport.objects.filter(status="completed").order_by("-week_ending").first()
        if not report:
            raise CommandError("no completed weekly report for that week")

        snap = report.data_snapshot or {}
        wk = report.week_ending
        week_label = f"week ending {wk.strftime('%b')} {wk.day}"
        report_link = f"{SITE}/reports/weekly/{wk.isoformat()}"

        # Gather one or more facts per company, strongest first.
        facts: dict[int, list[str]] = {}

        def add(cid, text):
            if cid:
                facts.setdefault(int(cid), []).append(text)

        for f in (snap.get("financings") or {}).get("items") or []:
            kind = (f.get("financing_type") or "financing").replace("_", " ")
            amt = _money(f.get("amount_raised_usd"))
            status = (f.get("status") or "").replace("_", " ")
            piece = f"announced a {kind}" + (f" of about {amt} USD" if amt else "")
            if status in ("closed", "completed"):
                piece = f"closed a {kind}" + (f" of about {amt} USD" if amt else "")
            if f.get("announced_date"):
                piece += f" on {_d(f['announced_date'])}"
            if f.get("lead_agent"):
                piece += f" (lead agent {f['lead_agent']})"
            add(f.get("company_id"), piece)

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
                    bits.append(f"AISC ${e['aisc_per_oz']}/oz")
                if e.get("mine_life_years") is not None:
                    bits.append(f"{e['mine_life_years']}-year mine life")
                if e.get("initial_capex_usd_millions") is not None:
                    bits.append(f"initial capex ${e['initial_capex_usd_millions']}M")
                if bits:
                    piece += f"; the {st} shows {', '.join(bits)}"
            add(t.get("company_id"), piece)

        for m in (snap.get("stock_movers") or [])[:20]:
            pct = m.get("weekly_return_pct")
            if pct is None:
                continue
            sign = "+" if pct >= 0 else ""
            add(m.get("company_id"), f"moved {sign}{pct:.1f}% on the week ({_d(m.get('start_date'))} to {_d(m.get('end_date'))})")

        # Headlines are kept apart from the lead facts and deduplicated: the
        # scraper can store one release twice, and a headline reads better
        # as a quoted line than as "put out a material release" three times.
        headlines: dict[int, list[str]] = {}
        for r in snap.get("material_releases") or []:
            title = _clean_title(r.get("title"))
            cid = r.get("company_id")
            if not title or not cid:
                continue
            seen = headlines.setdefault(int(cid), [])
            if title.lower() not in [h.lower() for h, _ in seen]:
                seen.append((title, _d(r.get("release_date"))))
        for cid in headlines:
            facts.setdefault(cid, [])

        if not facts:
            self.stdout.write("no featured companies in this week's snapshot")
            return

        # Rank: hard facts (financing, report, move) first, then headline count.
        ranked = sorted(
            facts.items(),
            key=lambda kv: (-len(kv[1]), -len(headlines.get(kv[0], [])), kv[0]),
        )[: opts["limit"]]
        companies = Company.objects.in_bulk([cid for cid, _ in ranked])

        lines = [f"# Bullboard snippets, {week_label} (report: {report_link})", "",
                 "Post only where the company genuinely had news; one board per company; never the same text twice.", ""]
        for cid, items in ranked:
            c = companies.get(cid)
            if not c:
                continue
            sym = stockhouse_symbol(c)
            board = f"{BULLBOARD}{sym}" if sym else "(no Stockhouse symbol on file; search the board by name)"
            name = c.name
            tag = f"${sym}" if sym else name
            heads = headlines.get(cid, [])[:2]
            if items:
                body = f"{name} {items[0]}"
                if len(items) > 1:
                    body += ", and " + items[1]
                body += "."
                if heads:
                    body += " Headlines: " + "; ".join(f"\"{h}\" ({d})" for h, d in heads) + "."
            else:
                body = f"{name} headlines: " + "; ".join(f"\"{h}\" ({d})" for h, d in heads) + "."
            snippet = (
                f"{tag} {week_label}: {body} Our profile has its projects, financing history, "
                f"resource estimates and news in one place: {profile_url(c)}\n"
                f"Disclosure: I run Junior Mining Intelligence, the site linked above."
            )
            lines += [f"## {name}", f"Board: {board}", "", snippet, ""]

        text = "\n".join(lines)
        self.stdout.write(text)
        if opts["out"]:
            with open(opts["out"], "w", encoding="utf-8") as fh:
                fh.write(text)
            self.stdout.write(self.style.SUCCESS(f"written to {opts['out']}"))
