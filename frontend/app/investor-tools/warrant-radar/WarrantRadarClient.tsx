"use client";

import { Fragment, useState, useEffect, useMemo } from "react";
import {
  formatMoney,
  participationLabel,
  type InsiderParticipation,
} from "@/lib/insiders";
import ExportButton from "@/components/ui/ExportButton";
import { toolsAPI } from "@/lib/api";
import { useToolView } from "@/lib/savedViews";
import { WARRANTS_NONE } from "@/lib/emptyStates";

/* ---------- types ---------- */

interface Tranche {
  // A round with two unit classes is two tranches (2026-11-28).
  tranche_key?: string;
  financing_id: number;
  company_id: number;
  company_name: string;
  ticker: string;
  exchange: string;
  financing_type: string;
  announced_date: string;
  expiry_date: string;
  days_to_expiry: number;
  strike_price: number;
  current_price: number | null;
  price_currency: string | null;
  in_the_money: boolean;
  pct_to_strike: number | null;
  units_issued: number;
  warrants_per_unit?: number;
  ratio_on_file?: boolean;
  est_warrants: number;
  est_proceeds: number;
  est_dilution_pct: number | null;
  insider_participation?: InsiderParticipation | null;
}

interface CompanyRow {
  company_id: number;
  company_name: string;
  ticker: string;
  exchange: string;
  current_price: number | null;
  price_currency: string | null;
  tranches: number;
  in_the_money_tranches: number;
  est_warrants: number;
  est_proceeds_if_all_exercised: number;
  est_proceeds_in_the_money: number;
  est_dilution_pct: number | null;
  next_expiry: string;
  lowest_strike: number;
  highest_strike: number;
  fully_funded_price: number;
  pct_to_fully_funded: number | null;
}

interface WallBucket {
  quarter: string;
  tranches: number;
  companies: number;
  est_warrants: number;
  est_proceeds: number;
  in_the_money: number;
}

interface RadarData {
  summary: {
    live_tranches: number;
    companies: number;
    est_warrants: number;
    in_the_money_tranches: number;
    out_of_money_tranches: number;
    est_proceeds_if_all_exercised: number;
    est_proceeds_in_the_money: number;
    next_expiry: string | null;
    excluded_implausible: number;
    tranches_ratio_on_file?: number;
    tranches_ratio_assumed?: number;
  };
  expiry_wall: WallBucket[];
  companies: CompanyRow[];
  tranches: Tranche[];
  tranches_truncated: boolean;
  assumptions: {
    warrant_coverage: number;
    warrants: string;
    currency: string;
    excluded: string;
  };
}

/* ---------- helpers ---------- */

function fmtMoney(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  if (v >= 1_000_000_000) return `$${(v / 1_000_000_000).toFixed(2)}B`;
  if (v >= 1_000_000) return `$${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `$${(v / 1_000).toFixed(0)}K`;
  return `$${Math.round(v).toLocaleString()}`;
}

function fmtCount(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  if (v >= 1_000_000_000) return `${(v / 1_000_000_000).toFixed(2)}B`;
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(0)}K`;
  return v.toLocaleString();
}

function fmtPrice(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return `$${v.toFixed(v < 1 ? 3 : 2)}`;
}

function fmtDate(iso: string): string {
  return new Date(iso + "T00:00:00").toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

/* ---------- page ---------- */

export default function WarrantRadarClient() {
  const [data, setData] = useState<RadarData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [coverage, setCoverage] = useState("0.5");
  const [search, setSearch] = useState("");
  const [onlyITM, setOnlyITM] = useState(false);
  const [expanded, setExpanded] = useState<number | null>(null);
  // One company's warrant book when the page was opened from another tool's
  // chips (?company_id=), the whole market otherwise. undefined until the URL
  // has been read, so the first request is already the scoped one rather
  // than a sector-wide fetch thrown away a moment later.
  const [scopeId, setScopeId] = useState<string | null | undefined>(undefined);

  // Read straight off window.location rather than useSearchParams, as
  // DilutionTrackerClient does: the page is statically prerendered, and the
  // hook forces the whole client tree into a Suspense boundary.
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get(
      "company_id",
    );
    // eslint-disable-next-line react-hooks/set-state-in-effect -- adopts ?company_id= once on mount; "Show every company" owns the same state
    setScopeId(requested && /^\d+$/.test(requested) ? requested : null);
  }, []);

  // A coverage or scope change shows the spinner and clears the old error in
  // the same render; the effect below only starts the request.
  const requestKey = `${coverage}|${scopeId ?? ""}`;
  const [fetchedKey, setFetchedKey] = useState(requestKey);
  if (fetchedKey !== requestKey) {
    setFetchedKey(requestKey);
    setLoading(true);
    setError(null);
  }

  useEffect(() => {
    if (scopeId === undefined) return;
    let cancelled = false;
    toolsAPI
      .warrantRadar({
        coverage,
        ...(scopeId ? { company_id: scopeId } : {}),
      })
      .then((d) => {
        if (cancelled) return;
        setData(d);
        // Scoped, the one company's tranches are the point: open them.
        if (scopeId) setExpanded(Number(scopeId));
      })
      .catch((e) => {
        if (!cancelled) setError(e?.message || "Could not load warrant data.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [coverage, scopeId]);

  const companies = useMemo(() => {
    if (!data) return [];
    const q = search.trim().toLowerCase();
    return data.companies.filter((c) => {
      if (onlyITM && c.in_the_money_tranches === 0) return false;
      if (!q) return true;
      return (
        c.company_name.toLowerCase().includes(q) ||
        (c.ticker || "").toLowerCase().includes(q)
      );
    });
  }, [data, search, onlyITM]);

  const maxWallProceeds = useMemo(
    () => Math.max(1, ...(data?.expiry_wall || []).map((w) => w.est_proceeds)),
    [data],
  );

  const s = data?.summary;
  const scopedName = scopeId
    ? (data?.companies.find((c) => String(c.company_id) === scopeId)
        ?.company_name ?? null)
    : null;

  // The scope in the address and named, for "Save this view"
  // (lib/savedViews.ts, 2026-12-02): "Show every company" takes
  // ?company_id= off, so a saved view and a reload agree with the page.
  useToolView(
    { company_id: scopeId ?? null },
    scopedName,
    scopeId !== undefined,
  );

  return (
    <>
      <section className="px-4 sm:px-6 lg:px-8 pb-16">
        <div className="max-w-7xl mx-auto">
          {scopeId && (
            <div className="glass-card rounded-xl p-4 mb-6 flex flex-wrap items-center gap-3">
              <span className="text-xs uppercase tracking-wider text-slate-500">
                Showing
              </span>
              <span className="inline-flex items-center px-2.5 py-1 rounded-full bg-gold-500/15 border border-gold-500/30 text-sm text-gold-300">
                {scopedName ?? (loading ? "Loading…" : "One company")}
              </span>
              <button
                type="button"
                onClick={() => {
                  setScopeId(null);
                  setExpanded(null);
                }}
                className="inline-flex min-h-11 items-center text-sm text-slate-400 hover:text-gold-400"
              >
                Show every company
              </button>
            </div>
          )}

          {loading && (
            <div className="glass-card rounded-xl p-10 text-center text-slate-400">
              Loading warrant book…
            </div>
          )}

          {error && !loading && (
            <div className="glass-card rounded-xl p-6 border-red-500/30">
              <p className="text-red-300 font-medium mb-1">
                Could not load warrant data
              </p>
              <p className="text-sm text-slate-400">{error}</p>
            </div>
          )}

          {data && !loading && (
            <>
              {/* Summary tiles */}
              <div className="grid grid-cols-2 lg:grid-cols-5 gap-4 mb-6">
                <Tile
                  label="Live tranches"
                  value={s!.live_tranches.toLocaleString()}
                  sub={`${s!.companies} companies`}
                />
                <Tile
                  label="Est. warrants outstanding"
                  value={fmtCount(s!.est_warrants)}
                  sub={
                    s!.tranches_ratio_on_file != null
                      ? `${s!.tranches_ratio_on_file} of ${s!.live_tranches} at their own ratio`
                      : `at ${data.assumptions.warrant_coverage} per unit`
                  }
                />
                <Tile
                  label="Treasury if all exercised"
                  value={fmtMoney(s!.est_proceeds_if_all_exercised)}
                  sub="native currency"
                />
                <Tile
                  label="Exercisable today"
                  value={fmtMoney(s!.est_proceeds_in_the_money)}
                  sub={`${s!.in_the_money_tranches} tranches in the money`}
                  accent
                />
                <Tile
                  label="Next expiry"
                  value={s!.next_expiry ? fmtDate(s!.next_expiry) : "—"}
                  sub={`${s!.out_of_money_tranches} tranches out of the money`}
                />
              </div>

              {/* Expiry wall */}
              <div className="glass-card rounded-xl p-5 mb-6">
                <div className="flex items-baseline justify-between mb-4 flex-wrap gap-2">
                  <h2 className="text-lg font-semibold text-slate-200">
                    Expiry wall
                  </h2>
                  <p className="text-xs text-slate-500">
                    When the overhang comes due, by quarter
                  </p>
                </div>
                <div className="overflow-x-auto">
                  <div className="flex items-end gap-2 min-w-[560px] h-40">
                    {data.expiry_wall.map((w) => (
                      <div
                        key={w.quarter}
                        className="flex-1 flex flex-col items-center justify-end gap-2 group"
                        title={`${w.quarter}: ${w.tranches} tranches across ${w.companies} companies, ${fmtMoney(w.est_proceeds)}`}
                      >
                        <span className="text-[10px] text-slate-400 tabular-nums">
                          {fmtMoney(w.est_proceeds)}
                        </span>
                        <div
                          className="w-full rounded-t bg-gold-500/40 group-hover:bg-gold-400/70 transition-colors"
                          style={{
                            height: `${Math.max(4, (w.est_proceeds / maxWallProceeds) * 100)}%`,
                          }}
                        />
                        <span className="text-[10px] text-slate-500 whitespace-nowrap">
                          {w.quarter}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Controls */}
              <div className="glass-card rounded-xl p-4 mb-6 flex flex-wrap items-end gap-4">
                <div className="flex-1 min-w-[200px]">
                  <label className="block text-xs text-slate-400 mb-1">
                    Search company or ticker
                  </label>
                  <input
                    type="text"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="e.g. Athena, AAG"
                    className="w-full bg-slate-800/60 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-gold-500/50"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">
                    Warrants per unit, where not on file
                  </label>
                  <select
                    value={coverage}
                    onChange={(e) => setCoverage(e.target.value)}
                    className="bg-slate-800/60 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-200 focus:outline-none focus:border-gold-500/50"
                  >
                    <option value="1">1 full warrant</option>
                    <option value="0.75">3/4 warrant</option>
                    <option value="0.5">1/2 warrant (typical)</option>
                    <option value="0.25">1/4 warrant</option>
                  </select>
                </div>
                <label className="flex items-center gap-2 text-sm text-slate-300 pb-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={onlyITM}
                    onChange={(e) => setOnlyITM(e.target.checked)}
                    className="accent-gold-500"
                  />
                  In the money only
                </label>
                <ExportButton
                  filename="warrant-overhang"
                  rows={companies}
                  columns={[
                    { label: "Company", value: (r) => r.company_name },
                    { label: "Ticker", value: (r) => r.ticker },
                    { label: "Price", value: (r) => r.current_price },
                    { label: "Tranches", value: (r) => r.tranches },
                    {
                      label: "In the money",
                      value: (r) => r.in_the_money_tranches,
                    },
                    { label: "Est warrants", value: (r) => r.est_warrants },
                    {
                      label: "Est proceeds if all exercised",
                      value: (r) => r.est_proceeds_if_all_exercised,
                    },
                    {
                      label: "Est proceeds in the money",
                      value: (r) => r.est_proceeds_in_the_money,
                    },
                    {
                      label: "Est dilution %",
                      value: (r) => r.est_dilution_pct,
                    },
                    { label: "Lowest strike", value: (r) => r.lowest_strike },
                    {
                      label: "Fully funded price",
                      value: (r) => r.fully_funded_price,
                    },
                    {
                      label: "% to fully funded",
                      value: (r) => r.pct_to_fully_funded,
                    },
                    { label: "Next expiry", value: (r) => r.next_expiry },
                  ]}
                />
              </div>

              {/* Company table */}
              <div className="glass-card rounded-xl overflow-hidden">
                {/* These tables are wider than a phone; say so rather than leaving the overflow to be discovered. */}
                <p className="lg:hidden px-4 pt-3 text-xs text-slate-500">
                  Swipe the table sideways to see all columns.
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full text-sm min-w-[900px]">
                    <thead>
                      <tr className="border-b border-slate-700/60 text-[11px] uppercase tracking-wider text-slate-500">
                        <th className="text-left px-4 py-3">Company</th>
                        <th className="text-right px-3 py-3">Price</th>
                        <th className="text-right px-3 py-3">
                          Fully funded at
                        </th>
                        <th className="text-right px-3 py-3">Move needed</th>
                        <th className="text-right px-3 py-3">Est. warrants</th>
                        <th className="text-right px-3 py-3">
                          Treasury if exercised
                        </th>
                        <th className="text-right px-3 py-3">Dilution</th>
                        <th className="text-right px-4 py-3">Next expiry</th>
                      </tr>
                    </thead>
                    <tbody>
                      {companies.map((c) => {
                        const isOpen = expanded === c.company_id;
                        const tranches = data.tranches.filter(
                          (t) => t.company_id === c.company_id,
                        );
                        return (
                          <Fragment key={c.company_id}>
                            <tr
                              onClick={() =>
                                setExpanded(isOpen ? null : c.company_id)
                              }
                              className="border-b border-slate-800/60 hover:bg-slate-800/30 cursor-pointer"
                            >
                              <td className="px-4 py-3">
                                <div className="font-medium text-slate-200">
                                  {c.company_name}
                                </div>
                                <div className="text-xs text-slate-500">
                                  {c.ticker}
                                  {c.in_the_money_tranches > 0 && (
                                    <span className="ml-2 text-emerald-400">
                                      {c.in_the_money_tranches} in the money
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="px-3 py-3 text-right tabular-nums text-slate-300">
                                {fmtPrice(c.current_price)}
                              </td>
                              <td className="px-3 py-3 text-right tabular-nums text-slate-300">
                                {fmtPrice(c.fully_funded_price)}
                              </td>
                              <td className="px-3 py-3 text-right tabular-nums">
                                {c.pct_to_fully_funded === null ? (
                                  <span className="text-slate-600">—</span>
                                ) : c.pct_to_fully_funded <= 0 ? (
                                  <span className="text-emerald-400">
                                    fully funded
                                  </span>
                                ) : (
                                  <span
                                    className={
                                      c.pct_to_fully_funded < 50
                                        ? "text-amber-300"
                                        : "text-slate-400"
                                    }
                                  >
                                    +{c.pct_to_fully_funded.toFixed(0)}%
                                  </span>
                                )}
                              </td>
                              <td className="px-3 py-3 text-right tabular-nums text-slate-300">
                                {fmtCount(c.est_warrants)}
                              </td>
                              <td className="px-3 py-3 text-right tabular-nums text-slate-200">
                                {fmtMoney(c.est_proceeds_if_all_exercised)}
                              </td>
                              <td className="px-3 py-3 text-right tabular-nums text-slate-400">
                                {c.est_dilution_pct === null
                                  ? "—"
                                  : `${c.est_dilution_pct.toFixed(1)}%`}
                              </td>
                              <td className="px-4 py-3 text-right text-slate-400 whitespace-nowrap">
                                {fmtDate(c.next_expiry)}
                              </td>
                            </tr>

                            {isOpen && (
                              <tr
                                key={`${c.company_id}-detail`}
                                className="bg-slate-900/60"
                              >
                                <td colSpan={8} className="px-4 py-4">
                                  <div className="text-xs uppercase tracking-wider text-slate-500 mb-2">
                                    Warrant book — {tranches.length} tranche
                                    {tranches.length === 1 ? "" : "s"}
                                  </div>
                                  {/* These tables are wider than a phone; say so rather than leaving the overflow to be discovered. */}
                                  <p className="lg:hidden px-4 pt-3 text-xs text-slate-500">
                                    Swipe the table sideways to see all columns.
                                  </p>
                                  <div className="overflow-x-auto">
                                    <table className="w-full text-xs min-w-[720px]">
                                      <thead>
                                        <tr className="text-slate-500 border-b border-slate-800">
                                          <th className="text-left py-2 pr-3">
                                            Raised
                                          </th>
                                          <th className="text-left py-2 pr-3">
                                            Type
                                          </th>
                                          <th className="text-right py-2 pr-3">
                                            Strike
                                          </th>
                                          <th className="text-right py-2 pr-3">
                                            Units
                                          </th>
                                          <th className="text-right py-2 pr-3">
                                            Est. warrants
                                          </th>
                                          <th className="text-right py-2 pr-3">
                                            Proceeds
                                          </th>
                                          <th className="text-right py-2 pr-3">
                                            Status
                                          </th>
                                          <th className="text-right py-2 pr-3">
                                            Expires
                                          </th>
                                          <th
                                            className="text-right py-2"
                                            title="Insider take-up of the round (SEDI placement filings)"
                                          >
                                            Insiders
                                          </th>
                                        </tr>
                                      </thead>
                                      <tbody>
                                        {tranches.map((t) => (
                                          <tr
                                            key={
                                              t.tranche_key ?? t.financing_id
                                            }
                                            className="border-b border-slate-800/50"
                                          >
                                            <td className="py-2 pr-3 text-slate-400">
                                              {fmtDate(t.announced_date)}
                                            </td>
                                            <td className="py-2 pr-3 text-slate-400">
                                              {t.financing_type.replace(
                                                /_/g,
                                                " ",
                                              )}
                                            </td>
                                            <td className="py-2 pr-3 text-right tabular-nums text-slate-300">
                                              {fmtPrice(t.strike_price)}
                                            </td>
                                            <td className="py-2 pr-3 text-right tabular-nums text-slate-400">
                                              {fmtCount(t.units_issued)}
                                            </td>
                                            <td className="py-2 pr-3 text-right tabular-nums text-slate-400">
                                              {fmtCount(t.est_warrants)}
                                            </td>
                                            <td className="py-2 pr-3 text-right tabular-nums text-slate-300">
                                              {fmtMoney(t.est_proceeds)}
                                            </td>
                                            <td className="py-2 pr-3 text-right">
                                              {t.in_the_money ? (
                                                <span className="text-emerald-400">
                                                  in the money
                                                </span>
                                              ) : t.pct_to_strike === null ? (
                                                <span className="text-slate-600">
                                                  no price
                                                </span>
                                              ) : (
                                                <span className="text-slate-500">
                                                  +{t.pct_to_strike.toFixed(0)}%
                                                  needed
                                                </span>
                                              )}
                                            </td>
                                            <td className="py-2 pr-3 text-right text-slate-400 whitespace-nowrap">
                                              {fmtDate(t.expiry_date)}
                                            </td>
                                            <td
                                              className="py-2 text-right text-gold-300 whitespace-nowrap"
                                              title={participationLabel(
                                                t.insider_participation,
                                              )}
                                            >
                                              {t.insider_participation
                                                ? `${formatMoney(t.insider_participation.value)} · ${t.insider_participation.insiders}`
                                                : "—"}
                                            </td>
                                          </tr>
                                        ))}
                                      </tbody>
                                    </table>
                                  </div>
                                </td>
                              </tr>
                            )}
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {companies.length === 0 && (
                  <div className="p-8 text-center text-slate-400 text-sm">
                    {scopeId && data.companies.length === 0
                      ? WARRANTS_NONE
                      : "No companies match those filters."}
                  </div>
                )}
              </div>

              {/* Assumptions — these numbers are estimates and should say so */}
              <div className="mt-6 glass-card rounded-xl p-5">
                <h3 className="text-sm font-semibold text-slate-300 mb-2">
                  How to read these numbers
                </h3>
                <ul className="text-xs text-slate-400 space-y-2 leading-relaxed">
                  <li>{data.assumptions.warrants}</li>
                  <li>{data.assumptions.currency}</li>
                  {data.summary.excluded_implausible > 0 && (
                    <li>{data.assumptions.excluded}</li>
                  )}
                  <li>
                    &ldquo;Fully funded at&rdquo; is the highest strike in a
                    company&rsquo;s live warrant book — the price at which every
                    outstanding warrant becomes exercisable, and the company
                    could be funded without another placement.
                  </li>
                </ul>
              </div>
            </>
          )}
        </div>
      </section>
    </>
  );
}

/* ---------- small components ---------- */

function Tile({
  label,
  value,
  sub,
  accent,
}: {
  label: string;
  value: string;
  sub?: string;
  accent?: boolean;
}) {
  return (
    <div className="glass-card rounded-xl p-4">
      <div className="text-[11px] uppercase tracking-wider text-slate-500 mb-1">
        {label}
      </div>
      <div
        className={`text-xl font-semibold tabular-nums ${accent ? "text-emerald-400" : "text-slate-200"}`}
      >
        {value}
      </div>
      {sub && <div className="text-[11px] text-slate-500 mt-1">{sub}</div>}
    </div>
  );
}
