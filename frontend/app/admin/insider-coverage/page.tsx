"use client";

/**
 * /admin/insider-coverage — which listed companies TMX Money does and does
 * not return SEDI insider filings for, with their market, plus the nightly
 * run history and the levers: fetch now, symbol override, disable.
 *
 * Backend: InsiderPipelineViewSet at /api/admin/insider-pipeline/.
 * Same list from the shell: `python manage.py insider_coverage`.
 */

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { companyHref } from "@/lib/companyUrl";
import { exchangeLabel } from "@/lib/companySeo";
import { formatDate } from "@/lib/insiders";

interface CoverageRow {
  company_id: number;
  company_name: string;
  company_slug: string;
  ticker_symbol: string;
  exchange: string;
  exchange_label: string;
  status: string;
  tmx_symbol: string;
  symbol_override: string;
  last_fetch_at: string | null;
  next_fetch_at: string | null;
  last_result: string;
  filings_count: number;
  latest_transaction_date: string | null;
  notes: string;
}

interface CoverageReport {
  listed_companies: number;
  by_status: Record<string, number>;
  never_fetched: number;
  not_covered: CoverageRow[];
  errors: CoverageRow[];
  disabled: CoverageRow[];
  pending: CoverageRow[];
}

interface Run {
  id: number;
  started_at: string;
  finished_at: string | null;
  duration_seconds: number | null;
  status: string;
  dry_run: boolean;
  companies_selected: number;
  companies_fetched: number;
  requests_made: number;
  filings_new: number;
  filings_updated: number;
  companies_covered: number;
  companies_no_data: number;
  companies_no_symbol: number;
  errors: number;
  error_message: string;
}

interface Status {
  listed_companies: number;
  never_fetched: number;
  coverage_by_status: Record<string, number>;
  companies_due_now: number;
  filings_total: number;
  filings_by_category: Record<string, number>;
  companies_with_filings: number;
  recent_runs: Run[];
}

const STATUS_LABEL: Record<string, string> = {
  covered: "Covered",
  no_data: "No data on TMX",
  no_symbol: "No TMX symbol",
  pending: "Pending",
  error: "Error",
  disabled: "Disabled",
};

function statusClass(status: string): string {
  switch (status) {
    case "covered":
      return "bg-emerald-500/15 text-emerald-300";
    case "no_data":
      return "bg-amber-500/15 text-amber-300";
    case "no_symbol":
      return "bg-slate-500/20 text-slate-300";
    case "error":
      return "bg-red-500/15 text-red-300";
    case "disabled":
      return "bg-slate-700 text-slate-400";
    default:
      return "bg-blue-500/15 text-blue-300";
  }
}

export default function InsiderCoveragePage() {
  const { user } = useAuth();
  const [status, setStatus] = useState<Status | null>(null);
  const [coverage, setCoverage] = useState<CoverageReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | "all" | null>(null);
  const [marketFilter, setMarketFilter] = useState("");

  const apiBase = process.env.NEXT_PUBLIC_API_URL;
  const authHeader = () => ({
    Authorization: `Bearer ${typeof window !== "undefined" ? localStorage.getItem("accessToken") : ""}`,
  });

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [s, c] = await Promise.all([
        fetch(`${apiBase}/admin/insider-pipeline/`, {
          headers: authHeader(),
          cache: "no-store",
        }),
        fetch(`${apiBase}/admin/insider-pipeline/coverage/`, {
          headers: authHeader(),
          cache: "no-store",
        }),
      ]);
      if (!s.ok || !c.ok) throw new Error(`HTTP ${s.status}/${c.status}`);
      setStatus(await s.json());
      setCoverage(await c.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, [apiBase]);

  useEffect(() => {
    load();
  }, [load]);

  const post = async (path: string, body: Record<string, unknown>) => {
    const res = await fetch(`${apiBase}/admin/insider-pipeline/${path}`, {
      method: "POST",
      headers: { ...authHeader(), "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  };

  const fetchNow = async (row?: CoverageRow) => {
    setBusy(row ? row.company_id : "all");
    setNotice(null);
    try {
      const data = await post(
        "fetch-now/",
        row ? { company_ids: [row.company_id], months: 36 } : {},
      );
      setNotice(
        row
          ? data.queued_behind_running
            ? `A fetch is running; ${row.company_name} is queued behind it and will start when it finishes (task ${data.task_id}).`
            : `Fetch dispatched for ${row.company_name} (task ${data.task_id}). Reload in a minute.`
          : `Fetch dispatched for the due set (task ${data.task_id}).`,
      );
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusy(null);
    }
  };

  const setOverride = async (row: CoverageRow) => {
    const value = window.prompt(
      `TMX symbol for ${row.company_name} (e.g. ABC or ABC:CNX). Leave empty to clear.`,
      row.symbol_override || row.tmx_symbol || "",
    );
    if (value === null) return;
    setBusy(row.company_id);
    try {
      await post("state/", {
        company_id: row.company_id,
        symbol_override: value.trim(),
      });
      setNotice(
        `Symbol override saved for ${row.company_name}; it is due on the next run.`,
      );
      await load();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusy(null);
    }
  };

  const setState = async (row: CoverageRow, next: "disabled" | "pending") => {
    setBusy(row.company_id);
    try {
      await post("state/", { company_id: row.company_id, status: next });
      await load();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusy(null);
    }
  };

  if (!user?.is_superuser) {
    return (
      <div className="text-center py-12">
        <h1 className="text-2xl font-bold text-slate-100 mb-4">
          Access Denied
        </h1>
        <p className="text-slate-400">Only superusers can access this page.</p>
      </div>
    );
  }

  const byStatus = status?.coverage_by_status || {};
  const notCovered = (coverage?.not_covered || []).filter(
    (r) => !marketFilter || r.exchange === marketFilter,
  );
  const markets = Array.from(
    new Set((coverage?.not_covered || []).map((r) => r.exchange)),
  ).sort();

  return (
    <div>
      <div className="mb-6 flex flex-col md:flex-row md:items-start md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-100 mb-2">
            Insider Coverage
          </h1>
          <p className="text-slate-400 max-w-3xl">
            SEDI insider filings arrive nightly at 21:30 ET from TMX Money, one
            request per listed company. TMX is keyed by ticker, so an issuer
            that renamed, changed symbol or moved boards comes back empty even
            though SEDI has its filings. Those companies are listed below with
            their market. Fix one by setting the symbol TMX knows it under, then
            fetch it.
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => fetchNow()}
          disabled={busy !== null}
        >
          {busy === "all" ? "Dispatching…" : "Run nightly fetch now"}
        </Button>
      </div>

      {notice && (
        <div className="mb-4 rounded-lg border border-gold-500/40 bg-gold-500/10 px-4 py-2 text-sm text-gold-200">
          {notice}
        </div>
      )}
      {error && <div className="mb-4 text-red-300">{error}</div>}
      {loading && <p className="text-slate-400">Loading…</p>}

      {status && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-8">
          <Tile
            label="Listed companies"
            value={status.listed_companies}
            sub={`${status.never_fetched} never fetched`}
          />
          <Tile
            label="Covered"
            value={byStatus.covered ?? 0}
            tone="text-emerald-300"
            sub={`${status.companies_with_filings} with filings`}
          />
          <Tile
            label="No data on TMX"
            value={byStatus.no_data ?? 0}
            tone="text-amber-300"
            sub="rechecked weekly"
          />
          <Tile
            label="No TMX symbol"
            value={byStatus.no_symbol ?? 0}
            tone="text-slate-300"
            sub="not TSX / TSX-V / CSE"
          />
          <Tile
            label="Filings"
            value={status.filings_total}
            sub={`${status.companies_due_now} companies due now`}
          />
        </div>
      )}

      {coverage && (
        <section className="mb-10">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <h2 className="text-lg font-semibold text-slate-100">
              Not covered by TMX Money ({notCovered.length})
            </h2>
            <div className="flex gap-1">
              <FilterPill
                active={marketFilter === ""}
                onClick={() => setMarketFilter("")}
                label="All markets"
              />
              {markets.map((m) => (
                <FilterPill
                  key={m}
                  active={marketFilter === m}
                  onClick={() => setMarketFilter(m)}
                  label={exchangeLabel(m) || "—"}
                />
              ))}
            </div>
          </div>
          {notCovered.length === 0 ? (
            <p className="text-slate-400">
              Every listed company that has been fetched came back with filings.
            </p>
          ) : (
            <CoverageTable
              rows={notCovered}
              busy={busy}
              onFetch={fetchNow}
              onOverride={setOverride}
              onState={setState}
            />
          )}
        </section>
      )}

      {coverage && coverage.errors.length > 0 && (
        <section className="mb-10">
          <h2 className="text-lg font-semibold text-red-300 mb-3">
            Last request failed ({coverage.errors.length})
          </h2>
          <CoverageTable
            rows={coverage.errors}
            busy={busy}
            onFetch={fetchNow}
            onOverride={setOverride}
            onState={setState}
          />
        </section>
      )}

      {coverage && coverage.pending.length > 0 && (
        <section className="mb-10">
          <h2 className="text-lg font-semibold text-blue-300 mb-3">
            Waiting for the next run ({coverage.pending.length})
          </h2>
          <p className="text-sm text-slate-400 mb-3">
            A symbol override or re-enable lands here until the nightly run,
            or until you press Fetch.
          </p>
          <CoverageTable
            rows={coverage.pending}
            busy={busy}
            onFetch={fetchNow}
            onOverride={setOverride}
            onState={setState}
          />
        </section>
      )}

      {coverage && coverage.disabled.length > 0 && (
        <section className="mb-10">
          <h2 className="text-lg font-semibold text-slate-400 mb-3">
            Disabled ({coverage.disabled.length})
          </h2>
          <CoverageTable
            rows={coverage.disabled}
            busy={busy}
            onFetch={fetchNow}
            onOverride={setOverride}
            onState={setState}
          />
        </section>
      )}

      {status && (
        <section>
          <h2 className="text-lg font-semibold text-slate-100 mb-3">
            Recent runs
          </h2>
          <div className="overflow-x-auto rounded-lg border border-slate-700">
            <table className="min-w-full text-sm">
              <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="px-3 py-2 text-left">Started</th>
                  <th className="px-3 py-2 text-left">Status</th>
                  <th className="px-3 py-2 text-right">Fetched</th>
                  <th className="px-3 py-2 text-right">Requests</th>
                  <th className="px-3 py-2 text-right">New</th>
                  <th className="px-3 py-2 text-right">Updated</th>
                  <th className="px-3 py-2 text-right">Covered</th>
                  <th className="px-3 py-2 text-right">No data</th>
                  <th className="px-3 py-2 text-right">Errors</th>
                  <th className="px-3 py-2 text-right">Secs</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {status.recent_runs.map((run) => (
                  <tr key={run.id}>
                    <td className="px-3 py-2 text-slate-300 whitespace-nowrap">
                      {new Date(run.started_at).toLocaleString("en-CA")}
                      {run.dry_run && (
                        <span className="ml-1 text-xs text-slate-500">dry</span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`rounded px-1.5 py-0.5 text-xs ${run.status === "completed" ? "bg-emerald-500/15 text-emerald-300" : run.status === "running" ? "bg-blue-500/15 text-blue-300" : "bg-red-500/15 text-red-300"}`}
                      >
                        {run.status}
                      </span>
                      {run.error_message && (
                        <span className="ml-2 text-xs text-red-300">
                          {run.error_message}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-300">
                      {run.companies_fetched}/{run.companies_selected}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-300">
                      {run.requests_made}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-emerald-300">
                      {run.filings_new}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-300">
                      {run.filings_updated}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-300">
                      {run.companies_covered}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-amber-300">
                      {run.companies_no_data}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-red-300">
                      {run.errors}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-400">
                      {run.duration_seconds ?? "—"}
                    </td>
                  </tr>
                ))}
                {status.recent_runs.length === 0 && (
                  <tr>
                    <td
                      colSpan={10}
                      className="px-3 py-6 text-center text-slate-400"
                    >
                      No runs yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function Tile({
  label,
  value,
  sub,
  tone = "text-slate-100",
}: {
  label: string;
  value: number;
  sub?: string;
  tone?: string;
}) {
  return (
    <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
      <div className="text-xs uppercase tracking-wide text-slate-500">
        {label}
      </div>
      <div className={`text-2xl font-semibold ${tone}`}>{value}</div>
      {sub && <div className="text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

function FilterPill({
  active,
  onClick,
  label,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`px-3 py-1 text-xs rounded-full border transition-colors ${
        active
          ? "bg-slate-700 text-slate-100 border-slate-500"
          : "text-slate-400 border-slate-700 hover:text-slate-200"
      }`}
    >
      {label}
    </button>
  );
}

function CoverageTable({
  rows,
  busy,
  onFetch,
  onOverride,
  onState,
}: {
  rows: CoverageRow[];
  busy: number | "all" | null;
  onFetch: (row: CoverageRow) => void;
  onOverride: (row: CoverageRow) => void;
  onState: (row: CoverageRow, next: "disabled" | "pending") => void;
}) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-700">
      <table className="min-w-full text-sm">
        <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
          <tr>
            <th className="px-3 py-2 text-left">Market</th>
            <th className="px-3 py-2 text-left">Ticker</th>
            <th className="px-3 py-2 text-left">Company</th>
            <th className="px-3 py-2 text-left">Symbol tried</th>
            <th className="px-3 py-2 text-left">Status</th>
            <th className="px-3 py-2 text-left">Last fetch</th>
            <th className="px-3 py-2 text-left">Result</th>
            <th className="px-3 py-2 text-right">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800">
          {rows.map((r) => (
            <tr key={r.company_id}>
              <td className="px-3 py-2 text-slate-200 whitespace-nowrap">
                {r.exchange_label || exchangeLabel(r.exchange) || "—"}
              </td>
              <td className="px-3 py-2 font-mono text-slate-300">
                {r.ticker_symbol || "—"}
              </td>
              <td className="px-3 py-2">
                <Link
                  href={`${companyHref({ id: r.company_id, slug: r.company_slug, name: r.company_name })}?tab=insiders`}
                  className="text-slate-100 hover:text-gold-300"
                >
                  {r.company_name}
                </Link>
              </td>
              <td className="px-3 py-2 font-mono text-slate-400">
                {r.symbol_override ? (
                  <span title="override">{r.symbol_override}*</span>
                ) : (
                  r.tmx_symbol || "—"
                )}
              </td>
              <td className="px-3 py-2">
                <span
                  className={`rounded px-1.5 py-0.5 text-xs ${statusClass(r.status)}`}
                >
                  {STATUS_LABEL[r.status] || r.status}
                </span>
              </td>
              <td className="px-3 py-2 text-slate-400 whitespace-nowrap">
                {formatDate(r.last_fetch_at)}
              </td>
              <td
                className="px-3 py-2 text-xs text-slate-500 max-w-[24rem] truncate"
                title={r.last_result}
              >
                {r.last_result}
              </td>
              <td className="px-3 py-2 text-right whitespace-nowrap">
                <div className="inline-flex gap-1">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onOverride(r)}
                    disabled={busy !== null}
                  >
                    Symbol
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onFetch(r)}
                    disabled={busy !== null || r.status === "disabled"}
                  >
                    {busy === r.company_id ? "…" : "Fetch"}
                  </Button>
                  {r.status === "disabled" ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => onState(r, "pending")}
                      disabled={busy !== null}
                    >
                      Enable
                    </Button>
                  ) : (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => onState(r, "disabled")}
                      disabled={busy !== null}
                    >
                      Disable
                    </Button>
                  )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
