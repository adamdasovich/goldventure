"use client";

import Link from "next/link";
import { trackDashboard } from "@/lib/analytics";
import type { CompanyBlock } from "@/components/dashboard/useBriefing";

const MAX_MOVERS = 6;

function fmtPct(v: number): string {
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

/**
 * The watchlist's biggest price moves over the briefing window, as one row
 * of chips above the briefing. Read from the briefing's own closes
 * (`price.change_pct`), not from market/top-movers, which ranks the whole
 * directory and cannot be narrowed to a watchlist.
 */
export default function WatchlistMovers({
  companies,
  windowDays,
}: {
  companies: CompanyBlock[];
  windowDays: number;
}) {
  const movers = companies
    .filter(
      (c): c is CompanyBlock & { price: { change_pct: number } } =>
        typeof c.price?.change_pct === "number" && c.price.change_pct !== 0,
    )
    .sort((a, b) => Math.abs(b.price.change_pct) - Math.abs(a.price.change_pct))
    .slice(0, MAX_MOVERS);
  if (movers.length === 0) return null;

  return (
    <section aria-label="Watchlist movers" className="mb-6">
      <p className="mb-2 text-xs uppercase tracking-widest text-gold-400/80">
        Watchlist movers · {windowDays} days
      </p>
      <div className="flex flex-wrap gap-2">
        {movers.map((c) => {
          const up = c.price.change_pct > 0;
          return (
            <Link
              key={c.company_id}
              href={`/companies/${c.company_id}`}
              onClick={() =>
                trackDashboard("panel_click", {
                  panel: "movers",
                  company_id: c.company_id,
                })
              }
              title={`${c.name}: ${fmtPct(c.price.change_pct)} over ${windowDays} days`}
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
                <span aria-hidden="true">{up ? "▲" : "▼"}</span>{" "}
                {fmtPct(c.price.change_pct)}
              </span>
            </Link>
          );
        })}
      </div>
    </section>
  );
}
