"use client";

import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { trackDashboard } from "@/lib/analytics";
import type { CompanyBlock } from "@/components/dashboard/useBriefing";

const MAX_MOVERS = 6;

function fmtPct(v: number): string {
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

/** "Mon, Nov 23" */
function shortDay(iso: string): string {
  return new Date(iso + "T00:00:00").toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
}

/**
 * The watchlist's biggest price moves in the last completed session, as one
 * row of chips above the briefing, each with its move over the briefing
 * window in the tooltip. Read from the briefing's own closes, not from a
 * directory-wide ranking, which cannot be narrowed to a watchlist.
 *
 * Until 2026-11-24 the chips ranked the window's change alone, so a name
 * that had risen the day before led the row as the week's biggest faller.
 * A briefing with no session on it falls back to the window's change.
 */
export default function WatchlistMovers({
  companies,
  windowDays,
  sessionDate,
}: {
  companies: CompanyBlock[];
  windowDays: number;
  sessionDate?: string | null;
}) {
  const sessionLabel = sessionDate ? shortDay(sessionDate) : null;
  const bySession = sessionLabel !== null;
  const movers = companies
    .map((c) => ({
      company: c,
      move: bySession ? c.price?.day_change_pct : c.price?.change_pct,
    }))
    .filter(
      (m): m is { company: CompanyBlock; move: number } =>
        typeof m.move === "number" && m.move !== 0,
    )
    .sort((a, b) => Math.abs(b.move) - Math.abs(a.move))
    .slice(0, MAX_MOVERS);
  if (movers.length === 0) return null;

  return (
    <section aria-label="Watchlist movers" className="mb-6">
      <p className="mb-2 text-xs uppercase tracking-widest text-gold-400/80">
        Watchlist movers · {sessionLabel ?? `${windowDays} days`}
      </p>
      <div className="flex flex-wrap gap-2">
        {movers.map(({ company: c, move }) => {
          const up = move > 0;
          const week = c.price?.change_pct;
          const title = sessionLabel
            ? `${c.name}: ${fmtPct(move)} on ${sessionLabel}${
                typeof week === "number"
                  ? `, ${fmtPct(week)} over ${windowDays} days`
                  : ""
              }`
            : `${c.name}: ${fmtPct(move)} over ${windowDays} days`;
          return (
            <Link
              key={c.company_id}
              href={companyHref({ id: c.company_id, slug: c.slug })}
              onClick={() =>
                trackDashboard("panel_click", {
                  panel: "movers",
                  company_id: c.company_id,
                })
              }
              title={title}
              className="inline-flex min-h-11 lg:min-h-9 items-center gap-2 rounded-full border border-slate-700/60 bg-slate-800/50 px-3 text-sm transition-colors hover:border-gold-500/40"
            >
              <span className="font-semibold text-slate-200">
                {c.ticker || c.name}
              </span>
              <span
                className={`tabular-nums font-medium ${
                  up ? "text-emerald-400" : "text-red-400"
                }`}
              >
                <span aria-hidden="true">{up ? "▲" : "▼"}</span> {fmtPct(move)}
              </span>
            </Link>
          );
        })}
      </div>
    </section>
  );
}
