"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { trackDashboard } from "@/lib/analytics";
import { companyHref } from "@/lib/companyUrl";
import { openFinancingsAPI, type OpenFinancingRow } from "@/lib/accountApi";

const PANEL_ROWS = 5;

/**
 * An approved company representative's own company, at the top of the
 * dashboard: the page they keep current and readers see.
 */
export function YourCompanyPanel({
  companyId,
  companyName,
}: {
  companyId: number;
  companyName?: string | null;
}) {
  return (
    <section
      aria-label="Your company"
      className="glass-card mb-6 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-gold-500/25 px-5 py-4"
    >
      <div className="min-w-0">
        <p className="text-xs uppercase tracking-widest text-gold-400/80">
          Your company
        </p>
        <p className="mt-0.5 truncate text-lg font-semibold text-white">
          {companyName || "Your company page"}
        </p>
      </div>
      <Link
        href={`/companies/${companyId}`}
        onClick={() =>
          trackDashboard("panel_click", {
            panel: "your_company",
            company_id: companyId,
          })
        }
        className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/50 px-4 text-sm font-medium text-gold-300 transition-colors hover:border-gold-400 hover:bg-gold-500/10"
      >
        Open the company page →
      </Link>
    </section>
  );
}

function fmtAmount(raw: string | null, exchange?: string | null): string {
  const v = raw == null ? NaN : parseFloat(raw);
  if (!Number.isFinite(v) || v <= 0) return "Amount not stated";
  // Amounts are in the round's own currency: CAD for the Canadian listings.
  const prefix = ["tsx", "tsxv", "cse"].includes((exchange ?? "").toLowerCase())
    ? "C$"
    : "$";
  if (v >= 1_000_000) return `${prefix}${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `${prefix}${Math.round(v / 1_000)}K`;
  return `${prefix}${Math.round(v).toLocaleString()}`;
}

function fmtDate(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso + "T00:00:00").toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

/**
 * For a broker or advisor: the five most recently announced open rounds,
 * from the Open Financings list, near the top of the dashboard.
 */
export function OpenFinancingsPanel() {
  const [rows, setRows] = useState<OpenFinancingRow[] | null>(null);
  const [total, setTotal] = useState(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    openFinancingsAPI
      .recent(PANEL_ROWS)
      .then((res) => {
        if (cancelled) return;
        setRows((res.results || []).slice(0, PANEL_ROWS));
        setTotal(res.total_count ?? res.results?.length ?? 0);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const click = (target: string) =>
    trackDashboard("panel_click", { panel: "open_financings", target });

  return (
    <section
      aria-labelledby="open-financings-panel-title"
      className="glass-card mb-8 rounded-2xl border border-gold-500/20 p-5 sm:p-6"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2
          id="open-financings-panel-title"
          className="text-xl font-semibold text-white"
        >
          Open Financings
        </h2>
        <Link
          href="/open-financings"
          onClick={() => click("all")}
          className="inline-flex min-h-11 items-center text-sm text-gold-400 hover:text-gold-300 lg:min-h-0"
        >
          {total > 0 ? `All ${total} open rounds →` : "All open rounds →"}
        </Link>
      </div>
      <p className="mt-1 text-sm text-slate-400">
        The latest rounds announced by junior miners and not yet closed.
      </p>

      {failed ? (
        <p className="mt-4 text-sm text-slate-500">
          Couldn&apos;t load the open rounds just now.
        </p>
      ) : rows === null ? (
        <div className="mt-4 space-y-2 animate-pulse">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="h-11 rounded-lg bg-slate-800/60" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <p className="mt-4 text-sm text-slate-500">No open rounds right now.</p>
      ) : (
        <ul className="mt-4 divide-y divide-slate-800">
          {rows.map((f) => (
            <li key={f.id}>
              <Link
                href={companyHref({
                  id: f.company_id,
                  slug: f.company_slug,
                })}
                onClick={() => click("company")}
                className="flex min-h-11 items-center justify-between gap-3 py-2 text-sm hover:text-gold-300"
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium text-slate-200">
                    {f.company_name}
                    {f.company_ticker && (
                      <span className="ml-2 text-xs text-slate-500">
                        {f.company_ticker}
                      </span>
                    )}
                  </span>
                  <span className="block text-xs text-slate-500">
                    {f.financing_type_display}
                    {f.announced_date
                      ? ` · announced ${fmtDate(f.announced_date)}`
                      : ""}
                  </span>
                </span>
                <span className="shrink-0 tabular-nums text-gold-300">
                  {f.is_locked
                    ? "Details on the list"
                    : fmtAmount(f.amount_raised_usd, f.company_exchange)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
