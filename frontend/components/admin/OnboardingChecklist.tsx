"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";

/**
 * What every pipeline holds for one company, and the button that fills in
 * the rest. Reads GET /api/admin/companies/{id}/backfill/ (live counts plus
 * the last backfill run's report, core/tasks_onboarding.py) and polls while
 * a run is in progress. Shown on /admin/companies after an onboarding and
 * for any company id typed into the "existing company" box.
 */

type StepReport = { status: string; detail: string; at?: string };

type Checklist = {
  company: {
    id: number;
    name: string;
    slug: string;
    ticker_symbol: string;
    exchange: string;
    website: string;
    description_chars: number;
    ceo_name: string;
    cfo_name: string;
    shares_outstanding: number | null;
    shares_outstanding_source: string;
    shares_outstanding_as_of: string | null;
    current_price: string | null;
    market_cap_usd: string | null;
    index_commodity: string;
    created_at: string;
  };
  exchanges: string[];
  prices: {
    closes: number;
    latest_date: string | null;
    latest_close: string | null;
  };
  insiders: {
    filings: number;
    state: string | null;
    last_fetch_at: string | null;
  };
  news: {
    releases: number;
    with_body: number;
    with_summary: number;
    linked_to_project: number;
    oldest: string | null;
    newest: string | null;
    chunks: number;
  };
  financing_flags: Record<string, number>;
  report_flags: {
    by_status: Record<string, number>;
    by_hunt: Record<string, number>;
  };
  documents: { processed: number; jobs: Record<string, number> };
  financial_documents: { catalogued: number; hunted: boolean };
  management: { people: number; read: boolean };
  projects: {
    count: number;
    with_country: number;
    with_coordinates: number;
    flagship: number;
  };
  steps: string[];
  report: {
    status: string;
    started_at?: string;
    finished_at?: string | null;
    detail?: string;
    steps: Record<string, StepReport>;
  } | null;
  queued_task: string | null;
};

const STEP_LABELS: Record<string, string> = {
  listing: "Listing (ticker + exchange)",
  share_count: "Share count from the exchange",
  price_history: "Price history (Yahoo)",
  price_today: "Today's quote and market cap",
  insiders: "Insider filings (SEDI via TMX)",
  financing_flags: "Financing flags, 12 months",
  report_flags: "Technical-report flags, 48 months",
  technical_hunt: "Technical report hunt",
  financial_documents: "Financial filings hunt",
  release_projects: "Releases linked to projects",
  project_locations: "Project countries",
  duplicates: "Duplicate releases merged",
  summaries: "Release summaries",
  executives: "CEO / CFO from the team page",
  profile_vector: "Profile vector (Socrates)",
  logo: "Logo drawn as an inline svg",
};

function sum(counts: Record<string, number> | undefined): number {
  return Object.values(counts || {}).reduce((a, b) => a + b, 0);
}

function fmtCounts(counts: Record<string, number> | undefined): string {
  const entries = Object.entries(counts || {}).filter(([, n]) => n > 0);
  if (!entries.length) return "none";
  return entries.map(([k, n]) => `${n} ${k || "unset"}`).join(", ");
}

function money(v: string | null): string {
  if (!v) return "";
  const n = Number(v);
  if (!Number.isFinite(n)) return v;
  return `US$${Math.round(n).toLocaleString()}`;
}

const STATUS_STYLE: Record<string, string> = {
  ok: "text-emerald-400",
  queued: "text-sky-400",
  running: "text-gold-400",
  skipped: "text-slate-400",
  blocked: "text-amber-400",
  failed: "text-red-400",
};

export default function OnboardingChecklist({
  companyId,
  accessToken,
}: {
  companyId: number;
  accessToken: string | null;
}) {
  const [data, setData] = useState<Checklist | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [ticker, setTicker] = useState("");
  const [exchange, setExchange] = useState("");
  const pollRef = useRef<NodeJS.Timeout | null>(null);
  // Written from load() and runBackfill(), read by the poll loop: the last
  // report status seen, and how long after a click to keep polling fast.
  const statusRef = useRef<string | undefined>(undefined);
  const activeUntilRef = useRef(0);

  const load = useCallback(async () => {
    if (!accessToken) return;
    try {
      const res = await fetch(`/api/admin/companies/${companyId}/backfill/`, {
        headers: { Authorization: `Bearer ${accessToken}` },
        cache: "no-store",
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(
          body.error || `Checklist request failed (${res.status})`,
        );
      }
      const payload: Checklist = await res.json();
      setData(payload);
      statusRef.current = payload.report?.status;
      setError(null);
      setTicker((t) => t || payload.company.ticker_symbol || "");
      setExchange((e) => e || payload.company.exchange || "");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not load the checklist",
      );
    }
  }, [companyId, accessToken]);

  // Poll fast (5 s) while a run is waiting or in progress, or for a few
  // minutes after "Run backfill" was clicked (the task has not written its
  // report yet); otherwise once a minute, which is enough for the dispatched
  // steps (insiders, hunts) that land later. Each GET is ~20 aggregate
  // queries, so a tab left open must not hit it every 5 s for an hour.
  useEffect(() => {
    let stopped = false;
    const tick = async () => {
      await load();
      if (stopped) return;
      const status = statusRef.current;
      const active =
        status === "running" ||
        status === "waiting" ||
        Date.now() < activeUntilRef.current;
      pollRef.current = setTimeout(tick, active ? 5000 : 60000);
    };
    pollRef.current = setTimeout(tick, 0);
    return () => {
      stopped = true;
      if (pollRef.current) clearTimeout(pollRef.current);
    };
  }, [load]);

  const runBackfill = async () => {
    if (!accessToken) return;
    setBusy(true);
    setError(null);
    try {
      // The listing fields go only when the company lacks one: a listed
      // company's symbol is not changed from here (fix_listing is), and the
      // server refuses a mismatch it would otherwise see from the prefill.
      const body: Record<string, string> = {};
      const current = data?.company;
      const hasListing = Boolean(current?.ticker_symbol && current?.exchange);
      if (!hasListing) {
        if (ticker.trim()) body.ticker_symbol = ticker.trim().toUpperCase();
        if (exchange) body.exchange = exchange;
      }
      const res = await fetch(`/api/admin/companies/${companyId}/backfill/`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify(body),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok)
        throw new Error(
          payload.error || `Backfill request failed (${res.status})`,
        );
      setData(payload);
      activeUntilRef.current = Date.now() + 3 * 60 * 1000;
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not start the backfill",
      );
    } finally {
      setBusy(false);
    }
  };

  if (!data && !error) {
    return (
      <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-6 text-slate-400">
        Loading the checklist for company {companyId}...
      </div>
    );
  }
  if (!data) {
    return (
      <div className="bg-red-500/10 border border-red-500/30 rounded-lg p-4 text-red-400">
        {error}
      </div>
    );
  }

  const c = data.company;
  const listed = Boolean(c.ticker_symbol && c.exchange);
  const report = data.report;
  const running = report?.status === "running" || report?.status === "waiting";
  const href = `/companies/${c.slug ? `${c.id}-${c.slug}` : c.id}`;

  const rows: { label: string; ok: boolean; value: string }[] = [
    {
      label: "Profile",
      ok: c.description_chars > 100,
      value: `${c.description_chars} chars of description${c.website ? `, ${c.website}` : ", no website"}`,
    },
    {
      label: "Listing",
      ok: listed,
      value: listed
        ? `${c.exchange.toUpperCase()}: ${c.ticker_symbol}`
        : "no ticker or exchange",
    },
    {
      label: "Share count",
      ok: Boolean(c.shares_outstanding),
      value: c.shares_outstanding
        ? `${c.shares_outstanding.toLocaleString()} (${c.shares_outstanding_source || "on file"}${c.shares_outstanding_as_of ? `, ${c.shares_outstanding_as_of}` : ""})`
        : "none",
    },
    {
      label: "Prices",
      ok: data.prices.closes >= 60,
      value: data.prices.closes
        ? `${data.prices.closes} closes, latest ${data.prices.latest_date} at ${data.prices.latest_close}${c.market_cap_usd ? `, market cap ${money(c.market_cap_usd)}` : ""}`
        : "no closes (the index entry rule wants 60)",
    },
    {
      label: "Insiders",
      ok: data.insiders.filings > 0 || data.insiders.state === "ok",
      value: data.insiders.state
        ? `${data.insiders.filings} filings, state ${data.insiders.state}`
        : "not fetched yet",
    },
    {
      label: "News",
      ok: data.news.releases > 0 && data.news.with_body === data.news.releases,
      value: data.news.releases
        ? `${data.news.releases} releases (${data.news.oldest} to ${data.news.newest}), ${data.news.with_body} with text, ${data.news.chunks} chunks embedded, ${data.news.with_summary} summarised, ${data.news.linked_to_project} linked to a project`
        : "no releases",
    },
    {
      label: "Financing flags",
      ok: sum(data.financing_flags) > 0,
      value: fmtCounts(data.financing_flags),
    },
    {
      label: "Technical reports",
      ok: data.documents.processed > 0,
      value: `${fmtCounts(data.report_flags.by_status)} flag(s); hunt: ${fmtCounts(data.report_flags.by_hunt)}; documents: ${data.documents.processed} processed, jobs ${fmtCounts(data.documents.jobs)}`,
    },
    {
      label: "Financial filings",
      ok: data.financial_documents.catalogued > 0,
      value: data.financial_documents.hunted
        ? `${data.financial_documents.catalogued} catalogued`
        : "not hunted yet",
    },
    {
      label: "Management",
      ok: data.management.people > 0,
      value: data.management.read
        ? `${data.management.people} people on the tab${c.ceo_name ? `, CEO ${c.ceo_name}` : ""}${c.cfo_name ? `, CFO ${c.cfo_name}` : ""}`
        : "team page not read yet",
    },
    {
      label: "Projects",
      ok:
        data.projects.count > 0 &&
        data.projects.with_country === data.projects.count,
      value: data.projects.count
        ? `${data.projects.count} projects, ${data.projects.with_country} with a country, ${data.projects.with_coordinates} with coordinates, ${data.projects.flagship} flagship${c.index_commodity ? `, index commodity ${c.index_commodity}` : ""}`
        : "no projects",
    },
  ];

  return (
    <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-6 space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-lg font-semibold text-slate-100">
            Onboarding checklist: {c.name}
          </h3>
          <p className="text-slate-400 text-sm mt-1">
            Company #{c.id}, added {new Date(c.created_at).toLocaleString()}.{" "}
            <Link href={href} className="text-gold-400 hover:text-gold-300">
              Open the profile
            </Link>
          </p>
        </div>
        <button
          onClick={runBackfill}
          disabled={busy || running || !accessToken}
          className="px-4 py-2 bg-gold-500 hover:bg-gold-600 text-slate-900 font-medium rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {running
            ? "Backfill running..."
            : busy
              ? "Starting..."
              : "Run backfill"}
        </button>
      </div>

      {!listed && (
        <div className="bg-amber-500/10 border border-amber-500/30 rounded-lg p-4 space-y-3">
          <p className="text-amber-300 text-sm">
            The scraper found no ticker. Prices, share count, insider filings
            and the JMI indexes all key on the symbol, so enter it and run the
            backfill.
          </p>
          <div className="flex flex-wrap gap-3">
            <input
              value={ticker}
              onChange={(e) => setTicker(e.target.value)}
              placeholder="Ticker, e.g. NAU"
              className="px-3 py-2 bg-slate-900 border border-slate-600 rounded-lg text-slate-100 placeholder-slate-500 focus:outline-none focus:border-gold-500 w-40"
            />
            <select
              value={exchange}
              onChange={(e) => setExchange(e.target.value)}
              className="px-3 py-2 bg-slate-900 border border-slate-600 rounded-lg text-slate-100 focus:outline-none focus:border-gold-500"
            >
              <option value="">Exchange</option>
              {data.exchanges.map((x) => (
                <option key={x} value={x}>
                  {x.toUpperCase()}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}

      {error && (
        <div className="p-3 bg-red-500/10 border border-red-500/30 rounded-lg text-red-400 text-sm">
          {error}
        </div>
      )}

      <table className="w-full text-sm">
        <tbody>
          {rows.map((row) => (
            <tr key={row.label} className="border-t border-slate-700/60">
              <td className="py-2 pr-3 w-5 align-top">
                <span
                  className={row.ok ? "text-emerald-400" : "text-slate-500"}
                >
                  {row.ok ? "✓" : "○"}
                </span>
              </td>
              <td className="py-2 pr-4 text-slate-300 whitespace-nowrap align-top">
                {row.label}
              </td>
              <td className="py-2 text-slate-400 break-words">{row.value}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {report && (
        <div>
          <h4 className="text-sm font-semibold text-slate-200 mb-2">
            Last backfill run:{" "}
            <span className={running ? "text-gold-400" : "text-slate-400"}>
              {report.status}
              {report.detail ? ` (${report.detail})` : ""}
            </span>
            {report.finished_at && (
              <span className="text-slate-500 font-normal">
                {" "}
                finished {new Date(report.finished_at).toLocaleString()}
              </span>
            )}
          </h4>
          <ul className="space-y-1 text-sm">
            {data.steps.map((name) => {
              const step = report.steps?.[name];
              if (!step) return null;
              return (
                <li key={name} className="flex gap-3">
                  <span
                    className={`w-16 shrink-0 ${STATUS_STYLE[step.status] || "text-slate-400"}`}
                  >
                    {step.status}
                  </span>
                  <span className="text-slate-300 shrink-0">
                    {STEP_LABELS[name] || name}
                  </span>
                  <span className="text-slate-500 break-words">
                    {step.detail}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
