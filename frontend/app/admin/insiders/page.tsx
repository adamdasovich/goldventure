"use client";

/**
 * /admin/insiders — the superuser's one-stop view of the insider feature:
 * pipeline status, this week's signals, a finder over every listed company
 * (coverage, conviction, filings) with one-click links to the profile tab,
 * the coverage row and the Django admin tables, and the run history.
 *
 * Backend: InsiderPipelineViewSet (/api/admin/insider-pipeline/*) plus the
 * public board endpoint, which the superuser's token unlocks.
 */

import Link from "next/link";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { exchangeLabel } from "@/lib/companySeo";
import { companyHref } from "@/lib/companyUrl";
import {
  convictionTone,
  fetchInsiderJson,
  formatDate,
  formatMoney,
  type InsiderBoard,
} from "@/lib/insiders";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";
const ADMIN_BASE_URL = API_URL.replace(/\/api\/?$/, "");

interface CompanyRow {
  company_id: number;
  name: string;
  slug: string;
  ticker_symbol: string;
  exchange: string;
  ceo_name: string;
  state_id: number | null;
  status: string;
  tmx_symbol: string;
  symbol_override: string;
  filings_count: number;
  conviction_score: number | null;
  conviction_label: string | null;
  latest_transaction_date: string | null;
  last_fetch_at: string | null;
  next_fetch_at: string | null;
  last_result: string;
}

interface Run {
  id: number;
  started_at: string;
  status: string;
  companies_fetched: number;
  companies_selected: number;
  filings_new: number;
  filings_updated: number;
  companies_no_data: number;
  errors: number;
  duration_seconds: number | null;
  error_message: string;
}

interface Status {
  listed_companies: number;
  never_fetched: number;
  coverage_by_status: Record<string, number>;
  companies_due_now: number;
  filings_total: number;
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

const SORTS = [
  { key: "conviction", label: "Conviction" },
  { key: "latest", label: "Latest trade" },
  { key: "filings", label: "Filings" },
  { key: "name", label: "Name" },
];

function statusClass(status: string): string {
  switch (status) {
    case "covered":
      return "bg-emerald-500/15 text-emerald-300";
    case "no_data":
      return "bg-amber-500/15 text-amber-300";
    case "error":
      return "bg-red-500/15 text-red-300";
    case "disabled":
      return "bg-slate-700 text-slate-400";
    case "no_symbol":
      return "bg-slate-500/20 text-slate-300";
    default:
      return "bg-blue-500/15 text-blue-300";
  }
}

export default function InsiderHubPage() {
  const { user } = useAuth();
  const [status, setStatus] = useState<Status | null>(null);
  const [rows, setRows] = useState<CompanyRow[]>([]);
  const [board, setBoard] = useState<InsiderBoard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | "all" | null>(null);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [marketFilter, setMarketFilter] = useState("");
  const [sort, setSort] = useState("conviction");

  const authHeader = () => ({
    Authorization: `Bearer ${typeof window !== "undefined" ? localStorage.getItem("accessToken") : ""}`,
  });

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [s, c] = await Promise.all([
        fetch(`${API_URL}/admin/insider-pipeline/`, {
          headers: authHeader(),
          cache: "no-store",
        }),
        fetch(`${API_URL}/admin/insider-pipeline/companies/?limit=1000`, {
          headers: authHeader(),
          cache: "no-store",
        }),
      ]);
      if (!s.ok || !c.ok) throw new Error(`HTTP ${s.status}/${c.status}`);
      setStatus(await s.json());
      setRows(await c.json());
      const controller = new AbortController();
      fetchInsiderJson<InsiderBoard>(
        "/insiders/recent/?days=7&limit=6",
        controller.signal,
      )
        .then(setBoard)
        .catch(() => setBoard(null));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const fetchNow = async (row?: CompanyRow) => {
    setBusy(row ? row.company_id : "all");
    setNotice(null);
    try {
      const res = await fetch(`${API_URL}/admin/insider-pipeline/fetch-now/`, {
        method: "POST",
        headers: { ...authHeader(), "Content-Type": "application/json" },
        body: JSON.stringify(
          row ? { company_ids: [row.company_id], months: 36 } : {},
        ),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setNotice(
        row
          ? data.queued_behind_running
            ? `A fetch is running; ${row.name} is queued behind it (task ${data.task_id}).`
            : `Fetch dispatched for ${row.name} (task ${data.task_id}). Reload in a minute.`
          : `Fetch dispatched for the due set (task ${data.task_id}).`,
      );
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusy(null);
    }
  };

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    let out = rows.filter(
      (r) =>
        (!q ||
          r.name.toLowerCase().includes(q) ||
          (r.ticker_symbol || "").toLowerCase().includes(q) ||
          (r.ceo_name || "").toLowerCase().includes(q)) &&
        (!statusFilter || r.status === statusFilter) &&
        (!marketFilter || r.exchange === marketFilter),
    );
    const byNull = (v: number | string | null) => (v == null ? 1 : 0);
    out = [...out].sort((a, b) => {
      if (sort === "conviction") {
        if (byNull(a.conviction_score) !== byNull(b.conviction_score))
          return byNull(a.conviction_score) - byNull(b.conviction_score);
        return (b.conviction_score ?? 0) - (a.conviction_score ?? 0);
      }
      if (sort === "latest")
        return (b.latest_transaction_date || "").localeCompare(
          a.latest_transaction_date || "",
        );
      if (sort === "filings") return b.filings_count - a.filings_count;
      return a.name.localeCompare(b.name);
    });
    return out;
  }, [rows, query, statusFilter, marketFilter, sort]);

  const convictionMix = useMemo(() => {
    const mix: Record<string, number> = {};
    for (const r of rows)
      if (r.conviction_label)
        mix[r.conviction_label] = (mix[r.conviction_label] || 0) + 1;
    return mix;
  }, [rows]);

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
  const lastRun = status?.recent_runs?.[0];
  const markets = Array.from(
    new Set(rows.map((r) => r.exchange).filter(Boolean)),
  ).sort();

  return (
    <div>
      <div className="mb-6 flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-100 mb-2">
            Insider Hub
          </h1>
          <p className="text-slate-400 max-w-3xl">
            Everything the insider feature knows, in one place: the nightly
            pipeline, this week&apos;s signals, and every listed company with
            its coverage, conviction score and filings. Names link to the
            profile&apos;s Insiders tab; the Django admin links open the raw
            tables.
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

      {/* quick links */}
      <div className="flex flex-wrap gap-2 mb-6">
        <QuickLink href="/insiders" label="Insider board" />
        <QuickLink href="/insiders/people" label="Most active insiders" />
        <QuickLink
          href="/investor-tools/insider-placements"
          label="Placement tracker"
        />
        <QuickLink href="/admin/insider-coverage" label="Coverage & runs" />
        <QuickLink
          href={`${ADMIN_BASE_URL}/admin/core/insiderfiling/`}
          label="Django: filings"
          external
        />
        <QuickLink
          href={`${ADMIN_BASE_URL}/admin/core/insidercoveragestate/`}
          label="Django: coverage rows"
          external
        />
        <QuickLink
          href={`${ADMIN_BASE_URL}/admin/core/insiderfetchrun/`}
          label="Django: runs"
          external
        />
      </div>

      {notice && (
        <div className="mb-4 rounded-lg border border-gold-500/40 bg-gold-500/10 px-4 py-2 text-sm text-gold-200">
          {notice}
        </div>
      )}
      {error && <div className="mb-4 text-red-300">{error}</div>}
      {loading && <p className="text-slate-400">Loading…</p>}

      {status && (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3 mb-8">
          <Tile
            label="Listed companies"
            value={`${status.listed_companies}`}
            sub={`${status.never_fetched} never fetched`}
          />
          <Tile
            label="Covered"
            value={`${byStatus.covered ?? 0}`}
            sub={`${(byStatus.no_data ?? 0) + (byStatus.no_symbol ?? 0)} not covered`}
            tone="text-emerald-300"
          />
          <Tile
            label="Filings"
            value={status.filings_total.toLocaleString()}
            sub={`${status.companies_with_filings} companies`}
          />
          <Tile
            label="Due tonight"
            value={`${status.companies_due_now}`}
            sub="21:30 ET on the default queue"
          />
          <Tile
            label="Last run"
            value={lastRun ? lastRun.status : "—"}
            sub={
              lastRun
                ? `${new Date(lastRun.started_at).toLocaleString("en-CA")} · ${lastRun.filings_new} new`
                : ""
            }
            tone={
              lastRun?.status === "completed"
                ? "text-emerald-300"
                : "text-red-300"
            }
          />
          <Tile
            label="Conviction mix"
            value={`${(convictionMix["Strong buying"] || 0) + (convictionMix["Buying"] || 0)} ▲ · ${(convictionMix["Selling"] || 0) + (convictionMix["Heavy selling"] || 0)} ▼`}
            sub={`${convictionMix["Neutral"] || 0} neutral · ${rows.filter((r) => r.status === "covered" && r.conviction_score == null).length} quiet`}
          />
        </div>
      )}

      {board && (
        <section className="mb-8 grid gap-4 lg:grid-cols-3">
          <SignalCard
            title="Net buyers, 7 days"
            tone="text-emerald-300"
            items={board.buyers.map((b) => ({
              id: b.company_id,
              slug: b.company_slug,
              name: b.company_name,
              line: `${formatMoney(b.net_value)} · ${b.insiders} insider${b.insiders === 1 ? "" : "s"} · conviction ${b.conviction_score ?? "—"}`,
            }))}
          />
          <SignalCard
            title="Net sellers, 7 days"
            tone="text-rose-300"
            items={board.sellers.map((s) => ({
              id: s.company_id,
              slug: s.company_slug,
              name: s.company_name,
              line: `${formatMoney(s.net_value)} · ${s.insiders} insider${s.insiders === 1 ? "" : "s"}`,
            }))}
          />
          <SignalCard
            title="Cluster buys, 7 days"
            tone="text-gold-300"
            items={(board.cluster_buys ?? []).map((c) => ({
              id: c.company_id,
              slug: c.company_slug,
              name: c.company_name,
              line: `${c.insiders} insiders · ${formatMoney(c.value)} · ${formatDate(c.first_date)}–${formatDate(c.last_date)}`,
            }))}
          />
        </section>
      )}

      {/* company finder */}
      <section className="mb-8">
        <div className="flex flex-wrap items-center gap-2 mb-3">
          <h2 className="text-lg font-semibold text-slate-100 mr-2">
            All companies ({filtered.length})
          </h2>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Company, ticker or CEO"
            className="bg-slate-900 border border-slate-700 rounded-md px-3 py-1.5 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-gold-400"
          />
          <div className="flex gap-1 flex-wrap">
            <Pill
              active={statusFilter === ""}
              onClick={() => setStatusFilter("")}
              label="Any status"
            />
            {Object.keys(STATUS_LABEL).map((s) => (
              <Pill
                key={s}
                active={statusFilter === s}
                onClick={() => setStatusFilter(s)}
                label={STATUS_LABEL[s]}
              />
            ))}
          </div>
          <div className="flex gap-1 flex-wrap">
            <Pill
              active={marketFilter === ""}
              onClick={() => setMarketFilter("")}
              label="All markets"
            />
            {markets.map((m) => (
              <Pill
                key={m}
                active={marketFilter === m}
                onClick={() => setMarketFilter(m)}
                label={exchangeLabel(m) || m}
              />
            ))}
          </div>
          <div className="flex gap-1 flex-wrap sm:ml-auto">
            {SORTS.map((s) => (
              <Pill
                key={s.key}
                active={sort === s.key}
                onClick={() => setSort(s.key)}
                label={`Sort: ${s.label}`}
              />
            ))}
          </div>
        </div>
        <div className="overflow-x-auto rounded-lg border border-slate-700">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-3 py-2 text-left">Market</th>
                <th className="px-3 py-2 text-left">Ticker</th>
                <th className="px-3 py-2 text-left">Company</th>
                <th className="px-3 py-2 text-left">Status</th>
                <th className="px-3 py-2 text-right">Conviction</th>
                <th className="px-3 py-2 text-right">Filings</th>
                <th className="px-3 py-2 text-right">Latest trade</th>
                <th className="px-3 py-2 text-right">Last fetch</th>
                <th className="px-3 py-2 text-right">Open</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {filtered.map((r) => (
                <tr key={r.company_id}>
                  <td className="px-3 py-2 text-slate-300 whitespace-nowrap">
                    {exchangeLabel(r.exchange) || "—"}
                  </td>
                  <td className="px-3 py-2 font-mono text-slate-300">
                    {r.ticker_symbol || "—"}
                  </td>
                  <td className="px-3 py-2">
                    <Link
                      href={`${companyHref({ id: r.company_id, slug: r.slug, name: r.name })}?tab=insiders`}
                      className="text-slate-100 hover:text-gold-300 font-medium"
                    >
                      {r.name}
                    </Link>
                    {r.symbol_override && (
                      <span
                        className="ml-2 text-[10px] uppercase text-amber-300"
                        title={`Symbol override ${r.symbol_override}`}
                      >
                        override
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <span
                      className={`rounded px-1.5 py-0.5 text-xs ${statusClass(r.status)}`}
                      title={r.last_result}
                    >
                      {STATUS_LABEL[r.status] || r.status}
                    </span>
                  </td>
                  <td
                    className={`px-3 py-2 text-right font-mono ${convictionTone(r.conviction_score)}`}
                    title={r.conviction_label || ""}
                  >
                    {r.conviction_score ?? "—"}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-slate-300">
                    {r.filings_count || "—"}
                  </td>
                  <td className="px-3 py-2 text-right text-slate-400 whitespace-nowrap">
                    {formatDate(r.latest_transaction_date)}
                  </td>
                  <td className="px-3 py-2 text-right text-slate-500 whitespace-nowrap">
                    {formatDate(r.last_fetch_at)}
                  </td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    <div className="inline-flex gap-1">
                      <a
                        href={`${ADMIN_BASE_URL}/admin/core/insiderfiling/?company__id__exact=${r.company_id}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-xs text-slate-400 hover:text-gold-300 px-1.5 py-1"
                        title="Filings in Django admin"
                      >
                        Filings
                      </a>
                      {r.state_id && (
                        <a
                          href={`${ADMIN_BASE_URL}/admin/core/insidercoveragestate/${r.state_id}/change/`}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-xs text-slate-400 hover:text-gold-300 px-1.5 py-1"
                          title="Coverage row in Django admin"
                        >
                          Row
                        </a>
                      )}
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => fetchNow(r)}
                        disabled={busy !== null || r.status === "disabled"}
                      >
                        {busy === r.company_id ? "…" : "Fetch"}
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
              {filtered.length === 0 && !loading && (
                <tr>
                  <td
                    colSpan={9}
                    className="px-3 py-6 text-center text-slate-400"
                  >
                    No companies match.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {status && status.recent_runs.length > 0 && (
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
                  <th className="px-3 py-2 text-right">New</th>
                  <th className="px-3 py-2 text-right">Updated</th>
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
                    <td className="px-3 py-2 text-right font-mono text-emerald-300">
                      {run.filings_new}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-300">
                      {run.filings_updated}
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
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function QuickLink({
  href,
  label,
  external = false,
}: {
  href: string;
  label: string;
  external?: boolean;
}) {
  const cls =
    "inline-flex items-center rounded-md border border-slate-700 bg-slate-800/50 px-3 py-1.5 text-sm text-slate-200 hover:border-gold-500/40 hover:text-gold-300";
  return external ? (
    <a href={href} target="_blank" rel="noopener noreferrer" className={cls}>
      {label} ↗
    </a>
  ) : (
    <Link href={href} className={cls}>
      {label} →
    </Link>
  );
}

function Tile({
  label,
  value,
  sub,
  tone = "text-slate-100",
}: {
  label: string;
  value: string;
  sub?: string;
  tone?: string;
}) {
  return (
    <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
      <div className="text-xs uppercase tracking-wide text-slate-500">
        {label}
      </div>
      <div className={`text-xl font-semibold ${tone}`}>{value}</div>
      {sub && <div className="text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

function Pill({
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
      className={`px-3 py-1 text-xs rounded-full border transition-colors ${active ? "bg-slate-700 text-slate-100 border-slate-500" : "text-slate-400 border-slate-700 hover:text-slate-200"}`}
    >
      {label}
    </button>
  );
}

function SignalCard({
  title,
  tone,
  items,
}: {
  title: string;
  tone: string;
  items: { id: number; slug?: string | null; name: string; line: string }[];
}) {
  return (
    <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
      <h3 className={`text-sm font-semibold mb-2 ${tone}`}>{title}</h3>
      {items.length === 0 ? (
        <p className="text-xs text-slate-500">None this week.</p>
      ) : (
        <ul className="space-y-1.5">
          {items.map((it) => (
            <li key={it.id} className="text-sm">
              <Link
                href={`${companyHref({ id: it.id, slug: it.slug, name: it.name })}?tab=insiders`}
                className="text-slate-100 hover:text-gold-300"
              >
                {it.name}
              </Link>
              <div className="text-xs text-slate-500">{it.line}</div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
