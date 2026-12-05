"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { toolsAPI } from "@/lib/api";
import {
  oneOf,
  plainText,
  useAdoptFromAddress,
  useToolView,
} from "@/lib/savedViews";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import ExportButton from "@/components/ui/ExportButton";

interface GradeResult {
  company_id: number;
  company_slug?: string | null;
  company_name: string;
  ticker: string;
  exchange: string;
  project_name: string;
  project_stage: string;
  country: string;
  commodity: string;
  grade: number;
  grade_unit: string;
  ounces: number;
  tonnes: number;
  gold_oz: number;
  silver_oz: number;
  npv_usd_m: number;
  irr_pct: number;
  aisc: number;
  stock_price: number;
  currency: string;
  /** Its place in the list as sorted. */
  rank?: number;
  /** Without the Inferred: its place in the full list, and the difference
   *  (positive: it stands higher without the Inferred). */
  rank_all?: number;
  rank_change?: number;
  /** The cut-off of each estimate counted, as the report states it. */
  cutoff_text?: string;
  measured_indicated_oz?: number;
  inferred_oz?: number;
}

interface GradeRankerResponse {
  results: GradeResult[];
  count: number;
  /** Without the Inferred: the full list's length under the same filters. */
  count_all?: number;
  filters?: { commodity?: string; basis?: string };
  basis_label?: string;
  basis_tooltip?: string;
  cutoff_note?: string;
  /** Without the Inferred: what the list lost, as sentences made by the API. */
  left?: { rows: number; lines: string[] };
  commodities: string[];
  stages: string[];
}

/* "Without the Inferred" (the personality layer, 2026-12-04). The label is
   the toggle's; the sentence beside it says what it does, since a tooltip
   cannot be reached on a phone. The API sends the same two strings
   (core/views/investor_tools.py pins them in a test); these stand until the
   first answer arrives. */
const MI_ONLY_TOGGLE = "Without the Inferred";
const MI_ONLY_LABEL = "Measured and Indicated only";
const MI_ONLY_TOOLTIP =
  "Ranks on Measured and Indicated only: the categories drilled closely enough to support a mine plan.";

const SORT_OPTIONS = [
  { value: "grade", label: "Grade (Highest)" },
  { value: "ounces", label: "Ounces (Largest)" },
  { value: "npv", label: "NPV (Highest)" },
  { value: "aisc", label: "AISC (Lowest)" },
];

const DEFAULT_COMMODITIES = [
  "Gold",
  "Silver",
  "Copper",
  "Lithium",
  "Uranium",
  "Nickel",
  "Zinc",
  "Cobalt",
  "Platinum",
  "Palladium",
];

function formatNumber(val: number | null | undefined, decimals = 2): string {
  if (val == null || isNaN(val)) return "--";
  if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(1)}M`;
  if (val >= 1_000) return `${(val / 1_000).toFixed(1)}K`;
  return val.toFixed(decimals);
}

function formatCurrency(val: number | null | undefined): string {
  if (val == null || isNaN(val)) return "--";
  return `$${val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function gradeColorClass(grade: number, maxGrade: number): string {
  if (maxGrade === 0) return "text-slate-300";
  const ratio = grade / maxGrade;
  if (ratio >= 0.75) return "text-emerald-400 font-semibold";
  if (ratio >= 0.5) return "text-emerald-500/80";
  if (ratio >= 0.25) return "text-slate-300";
  return "text-slate-400";
}

/** A row's move against the full list: ▲3, ▼12, or nothing when it kept
 *  its place. Arithmetic only: the two ranks are the API's. */
function RankChange({ change, was }: { change: number; was?: number }) {
  if (!change) return null;
  const up = change > 0;
  const places = Math.abs(change);
  return (
    <span
      data-testid="rank-change"
      title={was != null ? `#${was} with the Inferred` : undefined}
      aria-label={`${up ? "up" : "down"} ${places} place${places !== 1 ? "s" : ""} against the full list`}
      className={`ml-1.5 ${up ? "text-emerald-400" : "text-slate-400"}`}
    >
      {up ? "▲" : "▼"}
      {places}
    </span>
  );
}

function SkeletonRow() {
  return (
    <tr className="border-b border-slate-700/50">
      {Array.from({ length: 10 }).map((_, i) => (
        <td key={i} className="px-4 py-3">
          <div className="h-4 bg-slate-700/60 rounded animate-pulse" />
        </td>
      ))}
    </tr>
  );
}

export default function GradeRankerClient() {
  const [data, setData] = useState<GradeRankerResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [commodity, setCommodity] = useState("");
  const [sortBy, setSortBy] = useState("grade");
  const [stage, setStage] = useState("");
  const [minOunces, setMinOunces] = useState("");
  const [miOnly, setMiOnly] = useState(false);

  const [availableCommodities, setAvailableCommodities] =
    useState<string[]>(DEFAULT_COMMODITIES);
  const [availableStages, setAvailableStages] = useState<string[]>([]);

  // The filters in the address, read once and written back, for "Save
  // this view" (lib/savedViews.ts, 2026-12-02); defaults are left out.
  const adopted = useAdoptFromAddress((p) => {
    const c = plainText(p.get("commodity"), 40);
    if (c) setCommodity(c);
    const s = oneOf(
      p.get("sort"),
      SORT_OPTIONS.map((o) => o.value),
    );
    if (s) setSortBy(s);
    const st = plainText(p.get("stage"), 40);
    if (st) setStage(st);
    const oz = p.get("min_oz");
    if (oz && /^\d{1,9}$/.test(oz)) setMinOunces(oz);
    if (oneOf(p.get("basis"), ["mi"])) setMiOnly(true);
  });
  useToolView(
    {
      commodity: commodity || null,
      sort: sortBy !== "grade" ? sortBy : null,
      stage: stage || null,
      min_oz: minOunces || null,
      basis: miOnly ? "mi" : null,
    },
    [
      commodity,
      sortBy !== "grade"
        ? (SORT_OPTIONS.find((o) => o.value === sortBy)?.label ?? "")
        : "",
      stage.replace(/_/g, " "),
      minOunces ? `${Number(minOunces).toLocaleString("en-CA")}+ oz` : "",
      miOnly ? MI_ONLY_LABEL : "",
    ]
      .filter(Boolean)
      .join(", ") || null,
    adopted,
  );

  // Monotonic request counter: a slow earlier response must not overwrite
  // the result of a later change; only the newest request writes state.
  const fetchSeq = useRef(0);

  // A filter change shows the spinner and clears the old error in the same
  // render; the effect below only starts the request (the page starts
  // loading).
  const fetchKey = `${commodity}|${sortBy}|${stage}|${minOunces}|${miOnly}`;
  const [fetchedKey, setFetchedKey] = useState(fetchKey);
  if (fetchedKey !== fetchKey) {
    setFetchedKey(fetchKey);
    setLoading(true);
    setError(null);
  }

  // The request itself: state is set only in its handlers. reload() below
  // adds the spinner for the retry buttons.
  const fetchData = useCallback(() => {
    const seq = ++fetchSeq.current;
    const params: Record<string, string> = {};
    if (commodity) params.commodity = commodity;
    if (sortBy) params.sort = sortBy;
    if (stage) params.stage = stage;
    if (minOunces) params.min_ounces = minOunces;
    if (miOnly) params.basis = "mi";

    return toolsAPI
      .gradeRanker(params)
      .then((res) => {
        if (seq !== fetchSeq.current) return; // stale response
        setData(res);
        if (res.commodities?.length) setAvailableCommodities(res.commodities);
        if (res.stages?.length) setAvailableStages(res.stages);
      })
      .catch((err) => {
        if (seq !== fetchSeq.current) return;
        setError(
          (err as { message?: string } | undefined)?.message ||
            "Failed to load data",
        );
      })
      .finally(() => {
        if (seq === fetchSeq.current) setLoading(false);
      });
  }, [commodity, sortBy, stage, minOunces, miOnly]);

  const reload = () => {
    setLoading(true);
    setError(null);
    return fetchData();
  };

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const maxGrade = data?.results?.length
    ? Math.max(...data.results.map((r) => r.grade ?? 0))
    : 0;

  // What the size column holds: for a copper list the API ranks tonnes.
  const sizeLabel = data?.filters?.commodity === "copper" ? "Tonnes" : "Ounces";
  // The list the answer on screen was built for (the toggle moves first).
  const shownMiOnly = data?.filters?.basis === "mi";
  const leftLines = shownMiOnly ? (data?.left?.lines ?? []) : [];

  return (
    <>
      {/* Filters */}
      <section className="px-4 sm:px-6 lg:px-8 pb-4">
        <div className="max-w-7xl mx-auto">
          <div className="glass-card rounded-xl p-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4 items-end">
              {/* Commodity */}
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1.5">
                  Commodity
                </label>
                <select
                  value={commodity}
                  onChange={(e) => setCommodity(e.target.value)}
                  className="w-full bg-slate-800/80 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-200 focus:outline-none focus:border-gold-500 transition-colors"
                >
                  <option value="">All Commodities</option>
                  {availableCommodities.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>

              {/* Sort By */}
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1.5">
                  Sort By
                </label>
                <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value)}
                  className="w-full bg-slate-800/80 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-200 focus:outline-none focus:border-gold-500 transition-colors"
                >
                  {SORT_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              {/* Stage */}
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1.5">
                  Stage
                </label>
                <select
                  value={stage}
                  onChange={(e) => setStage(e.target.value)}
                  className="w-full bg-slate-800/80 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-200 focus:outline-none focus:border-gold-500 transition-colors"
                >
                  <option value="">All Stages</option>
                  {availableStages.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </div>

              {/* Min Ounces */}
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1.5">
                  Min Ounces
                </label>
                <input
                  type="number"
                  value={minOunces}
                  onChange={(e) => setMinOunces(e.target.value)}
                  placeholder="e.g. 100000"
                  className="w-full bg-slate-800/80 border border-slate-600 rounded-lg px-3 py-2 text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-gold-500 transition-colors"
                />
              </div>

              {/* Apply */}
              <div>
                <Button
                  variant="primary"
                  size="sm"
                  className="w-full"
                  onClick={reload}
                >
                  Apply Filters
                </Button>
              </div>
            </div>

            {/* Without the Inferred */}
            <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-slate-700/50 pt-3">
              <button
                type="button"
                role="switch"
                aria-checked={miOnly}
                onClick={() => setMiOnly((on) => !on)}
                title={data?.basis_tooltip ?? MI_ONLY_TOOLTIP}
                data-testid="without-inferred"
                className="inline-flex min-h-11 items-center gap-2.5 rounded-lg pr-2 text-sm font-medium text-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-500/60"
              >
                <span
                  aria-hidden="true"
                  className={`relative inline-block h-6 w-11 shrink-0 rounded-full transition-colors ${
                    miOnly ? "bg-gold-500" : "bg-slate-600"
                  }`}
                >
                  <span
                    className={`absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white transition-transform ${
                      miOnly ? "translate-x-5" : "translate-x-0"
                    }`}
                  />
                </span>
                {MI_ONLY_TOGGLE}
              </button>
              <p className="min-w-0 text-xs leading-relaxed text-slate-400">
                {data?.basis_tooltip ?? MI_ONLY_TOOLTIP}
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Results */}
      <section className="px-4 sm:px-6 lg:px-8 pb-16">
        <div className="max-w-7xl mx-auto">
          {/* Count */}
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 mb-3">
            <p className="text-sm text-slate-400">
              {loading
                ? "Loading results..."
                : data
                  ? shownMiOnly && data.count_all != null
                    ? `${data.count} of ${data.count_all} project${data.count_all !== 1 ? "s" : ""}`
                    : `${data.count} project${data.count !== 1 ? "s" : ""} found`
                  : ""}
            </p>
            {commodity && <Badge variant="gold">{commodity}</Badge>}
            {!loading && shownMiOnly && (
              <Badge variant="slate">
                {data?.basis_label || MI_ONLY_LABEL}
              </Badge>
            )}
            <ExportButton
              className="ml-auto"
              filename="grade-ranker"
              rows={data?.results ?? []}
              columns={[
                { label: "Company", value: (r) => r.company_name },
                { label: "Ticker", value: (r) => r.ticker },
                { label: "Exchange", value: (r) => r.exchange },
                { label: "Project", value: (r) => r.project_name },
                { label: "Stage", value: (r) => r.project_stage },
                { label: "Country", value: (r) => r.country },
                { label: "Commodity", value: (r) => r.commodity },
                { label: "Grade", value: (r) => r.grade },
                { label: "Grade unit", value: (r) => r.grade_unit },
                { label: "Cut-off (as reported)", value: (r) => r.cutoff_text },
                {
                  label: shownMiOnly
                    ? `${sizeLabel} (Measured and Indicated)`
                    : sizeLabel,
                  value: (r) => r.ounces,
                },
                {
                  label: "Measured and Indicated oz",
                  value: (r) => r.measured_indicated_oz,
                },
                { label: "Inferred oz", value: (r) => r.inferred_oz },
                {
                  label: "Rank with the Inferred",
                  value: (r) => r.rank_all,
                },
                { label: "Tonnes", value: (r) => r.tonnes },
                { label: "Gold oz", value: (r) => r.gold_oz },
                { label: "Silver oz", value: (r) => r.silver_oz },
                { label: "NPV USD M", value: (r) => r.npv_usd_m },
                { label: "IRR %", value: (r) => r.irr_pct },
                { label: "AISC", value: (r) => r.aisc },
                { label: "Price", value: (r) => r.stock_price },
                { label: "Currency", value: (r) => r.currency },
              ]}
            />
          </div>

          {/* Without the Inferred: what the list lost, counted by the API */}
          {!loading && !error && leftLines.length > 0 && (
            <div
              data-testid="left-the-list"
              className="mb-3 space-y-1 rounded-lg border border-slate-700/60 bg-slate-800/30 px-4 py-3 text-sm text-slate-300"
            >
              {leftLines.map((line) => (
                <p key={line}>{line}</p>
              ))}
            </div>
          )}

          {/* Error */}
          {error && (
            <div className="glass-card rounded-xl p-6 text-center">
              <p className="text-red-400 mb-3">{error}</p>
              <Button variant="secondary" size="sm" onClick={reload}>
                Retry
              </Button>
            </div>
          )}

          {/* Table */}
          {!error && (
            <div className="glass-card rounded-xl overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-slate-700">
                      <th className="px-4 py-3 text-left text-xs font-medium text-slate-400 uppercase tracking-wider">
                        Rank
                      </th>
                      <th className="px-4 py-3 text-left text-xs font-medium text-slate-400 uppercase tracking-wider">
                        Company
                      </th>
                      <th className="px-4 py-3 text-left text-xs font-medium text-slate-400 uppercase tracking-wider">
                        Project
                      </th>
                      <th className="px-4 py-3 text-left text-xs font-medium text-slate-400 uppercase tracking-wider">
                        Stage
                      </th>
                      <th className="px-4 py-3 text-right text-xs font-medium text-slate-400 uppercase tracking-wider">
                        Grade
                      </th>
                      <th className="px-4 py-3 text-right text-xs font-medium text-slate-400 uppercase tracking-wider">
                        Cut-off
                      </th>
                      <th className="px-4 py-3 text-right text-xs font-medium text-slate-400 uppercase tracking-wider">
                        {sizeLabel}
                      </th>
                      <th className="px-4 py-3 text-right text-xs font-medium text-slate-400 uppercase tracking-wider">
                        NPV ($M)
                      </th>
                      <th className="px-4 py-3 text-right text-xs font-medium text-slate-400 uppercase tracking-wider">
                        AISC ($/oz)
                      </th>
                      <th className="px-4 py-3 text-right text-xs font-medium text-slate-400 uppercase tracking-wider">
                        Stock Price
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {loading &&
                      Array.from({ length: 10 }).map((_, i) => (
                        <SkeletonRow key={i} />
                      ))}

                    {!loading &&
                      data?.results?.map((row, idx) => (
                        <tr
                          key={`${row.company_id}-${row.project_name}-${idx}`}
                          className="border-b border-slate-700/50 hover:bg-slate-800/40 transition-colors"
                        >
                          {/* Rank, and its move against the full list */}
                          <td className="px-4 py-3 text-slate-500 font-mono text-xs whitespace-nowrap">
                            {row.rank ?? idx + 1}
                            {shownMiOnly && row.rank_change != null && (
                              <RankChange
                                change={row.rank_change}
                                was={row.rank_all}
                              />
                            )}
                          </td>

                          {/* Company */}
                          <td className="px-4 py-3">
                            <Link
                              href={companyHref({
                                id: row.company_id,
                                slug: row.company_slug,
                              })}
                              className="text-gold-400 hover:text-gold-300 font-medium transition-colors"
                            >
                              {row.company_name}
                            </Link>
                            <div className="text-xs text-slate-500 mt-0.5">
                              {row.exchange}:{row.ticker}
                            </div>
                          </td>

                          {/* Project */}
                          <td className="px-4 py-3">
                            <span className="text-slate-200">
                              {row.project_name || "--"}
                            </span>
                            {row.country && (
                              <div className="text-xs text-slate-500 mt-0.5">
                                {row.country}
                              </div>
                            )}
                          </td>

                          {/* Stage */}
                          <td className="px-4 py-3">
                            <Badge
                              variant={
                                row.project_stage
                                  ?.toLowerCase()
                                  .includes("produc")
                                  ? "success"
                                  : row.project_stage
                                        ?.toLowerCase()
                                        .includes("feasib")
                                    ? "info"
                                    : "slate"
                              }
                            >
                              {row.project_stage || "--"}
                            </Badge>
                          </td>

                          {/* Grade */}
                          <td
                            className={`px-4 py-3 text-right font-mono ${gradeColorClass(row.grade ?? 0, maxGrade)}`}
                          >
                            {row.grade != null ? row.grade.toFixed(2) : "--"}
                            {row.grade_unit && (
                              <span className="text-xs text-slate-500 ml-1">
                                {row.grade_unit}
                              </span>
                            )}
                          </td>

                          {/* Cut-off, as the report states it */}
                          <td className="px-4 py-3 text-right text-slate-400 font-mono whitespace-nowrap">
                            {row.cutoff_text || "--"}
                          </td>

                          {/* Ounces */}
                          <td className="px-4 py-3 text-right text-slate-300 font-mono">
                            {formatNumber(row.ounces, 0)}
                          </td>

                          {/* NPV */}
                          <td className="px-4 py-3 text-right text-slate-300 font-mono">
                            {row.npv_usd_m != null
                              ? `$${formatNumber(row.npv_usd_m, 1)}`
                              : "--"}
                          </td>

                          {/* AISC */}
                          <td className="px-4 py-3 text-right text-slate-300 font-mono">
                            {row.aisc != null ? formatCurrency(row.aisc) : "--"}
                          </td>

                          {/* Stock Price */}
                          <td className="px-4 py-3 text-right text-slate-200 font-mono">
                            {row.stock_price != null
                              ? `${formatCurrency(row.stock_price)} ${row.currency || ""}`
                              : "--"}
                          </td>
                        </tr>
                      ))}

                    {!loading && data?.results?.length === 0 && (
                      <tr>
                        <td
                          colSpan={10}
                          className="px-4 py-12 text-center text-slate-500"
                        >
                          No results found. Try adjusting your filters.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              {data?.cutoff_note && (
                <p className="border-t border-slate-700/50 px-4 py-3 text-xs leading-relaxed text-slate-500">
                  {data.cutoff_note}
                </p>
              )}
            </div>
          )}
        </div>
      </section>
    </>
  );
}
