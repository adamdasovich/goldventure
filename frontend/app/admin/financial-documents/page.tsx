"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";

interface FinancialDocument {
  id: number;
  company: number;
  company_name: string;
  company_slug: string;
  document: number | null;
  doc_kind: string;
  doc_kind_label: string;
  fiscal_year: number | null;
  fiscal_quarter: number | null;
  period_end: string | null;
  period_end_inferred: boolean;
  period_label: string;
  includes_mda: boolean;
  title: string;
  source_url: string;
  source_page: string;
  link_text: string;
  file_size_mb: string | null;
  status: string;
  classification_score: number;
  sections_indexed: string[];
  chunks_count: number;
  review_flags: string[];
  needs_review: boolean;
  reviewed_flags: string[];
  error_message: string;
  job_status: string | null;
  discovered_at: string;
  queued_at: string | null;
  processed_at: string | null;
}

interface PipelineStatus {
  documents_by_status: Record<string, number>;
  processed_by_kind: Record<string, number>;
  companies_with_processed_documents: number;
  needs_review: number;
  gpu_jobs_by_status: Record<string, number>;
}

const STATUS_TABS: { value: string; label: string; hint: string }[] = [
  {
    value: "processed",
    label: "Processed",
    hint: "Text extracted on the GPU, sections classified, searchable by the assistant.",
  },
  {
    value: "queued",
    label: "Queued",
    hint: "Waiting for, or on, the GPU droplet.",
  },
  {
    value: "discovered",
    label: "Discovered",
    hint: "Catalogued on the company site; queued on a later visit (60 per night across all companies).",
  },
  {
    value: "review",
    label: "Needs review",
    hint: "Live rows the parser is not sure about; see the flags on each card. Archived and rejected rows keep their flags but are not listed. Mark reviewed clears a card whose flags you have checked.",
  },
  {
    value: "failed",
    label: "Failed",
    hint: "The GPU job failed. Requeue once the cause is fixed.",
  },
  {
    value: "rejected",
    label: "Rejected",
    hint: "Not a financial filing, or rejected by a superuser. Never auto-queued again.",
  },
  {
    value: "archived",
    label: "Archived",
    hint: "Outside the three-year backfill window, or catalogued only (AIFs). Queue by hand with Requeue.",
  },
];

const SECTION_LABELS: Record<string, string> = {
  auditor_report: "Auditor",
  balance_sheet: "Balance sheet",
  income_statement: "Income",
  equity_changes: "Equity",
  cash_flow: "Cash flow",
  notes: "Notes",
  mda_overview: "Overview",
  mda_highlights: "Highlights",
  mda_exploration: "Exploration",
  mda_results: "Results",
  mda_liquidity: "Liquidity",
  mda_related_party: "Related party",
  mda_share_data: "Share data",
  mda_risks: "Risks",
  mda_outlook: "Outlook",
  mda_other: "Other",
  front_matter: "Cover",
  unclassified: "Unclassified",
};

function statusBadge(status: string): string {
  switch (status) {
    case "processed":
      return "bg-emerald-500/20 text-emerald-300";
    case "queued":
      return "bg-blue-500/20 text-blue-300";
    case "discovered":
      return "bg-amber-500/20 text-amber-300";
    case "failed":
      return "bg-red-500/20 text-red-300";
    case "rejected":
      return "bg-slate-600/40 text-slate-300";
    default:
      return "bg-slate-600/30 text-slate-300";
  }
}

function fileName(url: string): string {
  try {
    const path = new URL(url).pathname;
    return decodeURIComponent(path.split("/").filter(Boolean).pop() || url);
  } catch {
    return url;
  }
}

function formatDate(value: string | null): string {
  if (!value) return "";
  return new Date(value).toLocaleDateString("en-CA", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

export default function FinancialDocumentsPage() {
  const { user, accessToken } = useAuth();
  const [rows, setRows] = useState<FinancialDocument[]>([]);
  const [summary, setSummary] = useState<PipelineStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [tab, setTab] = useState("processed");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState<number | null>(null);

  const apiBase = process.env.NEXT_PUBLIC_API_URL;
  // The admin layout renders this page only once the auth state has loaded,
  // so the token is already here; no header at all when it is missing.
  const authHeader = (): Record<string, string> =>
    accessToken ? { Authorization: `Bearer ${accessToken}` } : {};

  // A tab or search change shows the spinner and clears the old error in
  // the same render; the effect below only starts the request (the page
  // starts in the loading state).
  const fetchKey = `${tab}|${search}`;
  const [fetchedKey, setFetchedKey] = useState(fetchKey);
  if (fetchedKey !== fetchKey) {
    setFetchedKey(fetchKey);
    setLoading(true);
    setError(null);
  }

  // The requests themselves: state is set only in their handlers.
  // reloadRows() below adds the spinner for the refetch after an action.
  const fetchRows = () => {
    const params = new URLSearchParams({ limit: "300" });
    if (tab === "review") params.set("needs_review", "1");
    else params.set("status", tab);
    if (search) params.set("q", search);
    return Promise.all([
      fetch(`${apiBase}/admin/financial-pipeline/documents/?${params}`, {
        headers: authHeader(),
      }),
      fetch(`${apiBase}/admin/financial-pipeline/`, {
        headers: authHeader(),
      }),
    ])
      .then(async ([rowsRes, summaryRes]) => {
        if (!rowsRes.ok)
          throw new Error("Failed to load the financial filings");
        setRows(await rowsRes.json());
        if (summaryRes.ok) setSummary(await summaryRes.json());
      })
      .catch((e) => {
        setError((e as Error).message);
      })
      .finally(() => setLoading(false));
  };

  const reloadRows = () => {
    setLoading(true);
    setError(null);
    return fetchRows();
  };

  useEffect(() => {
    fetchRows();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- fetchRows is recreated each render; depending on it would refetch in a loop
  }, [tab, search]);

  const act = async (
    row: FinancialDocument,
    action: "requeue" | "reject" | "mark-reviewed",
  ) => {
    let reason = "";
    if (action === "reject") {
      const typed = window.prompt(
        `Reject "${row.title}" for ${row.company_name}? It will never be auto-queued again. Reason (optional):`,
      );
      if (typed === null) return;
      reason = typed;
    }
    try {
      setBusy(row.id);
      const res = await fetch(
        `${apiBase}/admin/financial-pipeline/${row.id}/${action}/`,
        {
          method: "POST",
          headers: { ...authHeader(), "Content-Type": "application/json" },
          body: JSON.stringify(action === "reject" ? { reason } : {}),
        },
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok)
        throw new Error(data.error || `Request failed (${res.status})`);
      setNotice(
        action === "requeue"
          ? `Queued ${row.title} for ${row.company_name} (job ${data.job_id}, ${data.job_status}).`
          : action === "reject"
            ? `Rejected ${row.title} for ${row.company_name}.`
            : `Marked ${row.title} for ${row.company_name} reviewed (${(data.cleared || []).join(", ")}).`,
      );
      reloadRows();
    } catch (e) {
      setError((e as Error).message);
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

  const byStatus = summary?.documents_by_status || {};
  const byKind = summary?.processed_by_kind || {};

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-100 mb-2">
          Financial Filings
        </h1>
        <p className="text-slate-400 max-w-3xl">
          Annual reports, quarterly financial statements and MD&amp;A collected
          from company websites each night at 04:05 ET and processed on the GPU.
          A processed filing has its balance sheet, cash flow, notes and
          MD&amp;A sections classified and is searchable by the assistant.
        </p>
      </div>

      {summary && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-6">
          <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
            <div className="text-xs uppercase tracking-wide text-slate-500">
              Processed
            </div>
            <div className="text-2xl font-semibold text-emerald-300">
              {byStatus.processed ?? 0}
            </div>
            <div className="text-xs text-slate-500">
              {summary.companies_with_processed_documents} companies
            </div>
          </div>
          <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
            <div className="text-xs uppercase tracking-wide text-slate-500">
              Queued
            </div>
            <div className="text-2xl font-semibold text-blue-300">
              {byStatus.queued ?? 0}
            </div>
            <div className="text-xs text-slate-500">
              {summary.gpu_jobs_by_status?.pending ?? 0} GPU jobs pending
            </div>
          </div>
          <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
            <div className="text-xs uppercase tracking-wide text-slate-500">
              Catalogued
            </div>
            <div className="text-2xl font-semibold text-slate-100">
              {Object.values(byStatus).reduce((a, b) => a + b, 0)}
            </div>
            <div className="text-xs text-slate-500">
              {byStatus.discovered ?? 0} waiting, {byStatus.archived ?? 0}{" "}
              archived
            </div>
          </div>
          <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
            <div className="text-xs uppercase tracking-wide text-slate-500">
              Needs review
            </div>
            <div className="text-2xl font-semibold text-amber-300">
              {summary.needs_review}
            </div>
            <div className="text-xs text-slate-500">
              {Object.entries(byKind)
                .map(([k, n]) => `${n} ${k.replace("_", " ")}`)
                .join(", ")}
            </div>
          </div>
        </div>
      )}

      <div className="mb-3 flex gap-2 flex-wrap items-center">
        {STATUS_TABS.map((t) => (
          <button
            key={t.value}
            onClick={() => setTab(t.value)}
            title={t.hint}
            className={`px-4 py-2 rounded-lg transition-colors ${
              tab === t.value
                ? "bg-gold-500 text-slate-900"
                : "bg-slate-800 text-slate-400 hover:bg-slate-700"
            }`}
          >
            {t.label}
            {t.value === "review" ? (
              summary ? (
                <span className="ml-2 opacity-70">{summary.needs_review}</span>
              ) : null
            ) : (
              <span className="ml-2 opacity-70">{byStatus[t.value] ?? 0}</span>
            )}
          </button>
        ))}
        <form
          className="ml-auto flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setSearch(query.trim());
          }}
        >
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Company name"
            className="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-slate-100 placeholder-slate-500 focus:outline-none focus:border-gold-500"
          />
          <Button variant="secondary" type="submit">
            Search
          </Button>
          {search && (
            <Button
              variant="secondary"
              type="button"
              onClick={() => {
                setQuery("");
                setSearch("");
              }}
            >
              Clear
            </Button>
          )}
        </form>
      </div>

      <p className="text-xs text-slate-500 mb-4 max-w-3xl">
        {STATUS_TABS.find((t) => t.value === tab)?.hint}
      </p>

      {notice && (
        <div className="bg-emerald-500/10 border border-emerald-500/50 rounded-lg p-4 mb-6 flex justify-between gap-4">
          <p className="text-emerald-300">{notice}</p>
          <button
            onClick={() => setNotice(null)}
            className="text-emerald-400 hover:text-emerald-200"
          >
            Dismiss
          </button>
        </div>
      )}

      {error && (
        <div className="bg-red-500/10 border border-red-500/50 rounded-lg p-4 mb-6">
          <p className="text-red-400">{error}</p>
        </div>
      )}

      {loading && (
        <div className="text-center py-12">
          <div className="animate-spin w-8 h-8 border-2 border-gold-500 border-t-transparent rounded-full mx-auto" />
        </div>
      )}

      {!loading && !error && rows.length === 0 && (
        <div className="text-center py-12">
          <p className="text-slate-400">No filings in this state.</p>
        </div>
      )}

      {!loading && !error && rows.length > 0 && (
        <div className="space-y-3">
          {rows.map((row) => (
            <div
              key={row.id}
              className="bg-slate-800/50 border border-slate-700 rounded-lg p-5"
            >
              <div className="flex items-start justify-between gap-4">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-3 flex-wrap mb-1">
                    <a
                      href={`/companies/${row.company_slug || row.company}`}
                      className="text-lg font-semibold text-slate-100 hover:text-gold-400"
                    >
                      {row.company_name}
                    </a>
                    <span
                      className={`px-2 py-0.5 rounded text-xs ${statusBadge(row.status)}`}
                    >
                      {row.status}
                    </span>
                    {row.needs_review && (
                      <span className="px-2 py-0.5 rounded text-xs bg-amber-500/20 text-amber-300">
                        needs review
                      </span>
                    )}
                  </div>
                  <div className="text-slate-200">{row.title}</div>
                  <div className="text-sm text-slate-400 mt-1 flex flex-wrap gap-x-4 gap-y-1">
                    <span>{row.doc_kind_label}</span>
                    <span>{row.period_label}</span>
                    {row.period_end && (
                      <span>
                        period ended {row.period_end}
                        {row.period_end_inferred ? " (inferred)" : ""}
                      </span>
                    )}
                    {row.file_size_mb && <span>{row.file_size_mb} MB</span>}
                    {row.status === "processed" && (
                      <span>
                        {row.chunks_count} chunks, processed{" "}
                        {formatDate(row.processed_at)}
                      </span>
                    )}
                    {row.status === "queued" && row.job_status && (
                      <span>GPU job {row.job_status}</span>
                    )}
                  </div>
                  {row.sections_indexed.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {row.sections_indexed.map((s) => (
                        <span
                          key={s}
                          className="px-2 py-0.5 rounded text-xs bg-slate-700/60 text-slate-300"
                        >
                          {SECTION_LABELS[s] || s}
                        </span>
                      ))}
                    </div>
                  )}
                  {row.review_flags.length > 0 && (
                    <div className="mt-2 text-xs text-amber-400/90">
                      Flags: {row.review_flags.join(", ")}
                      {row.reviewed_flags?.length > 0 && (
                        <span className="text-slate-500">
                          {" "}
                          (reviewed: {row.reviewed_flags.join(", ")})
                        </span>
                      )}
                    </div>
                  )}
                  {row.error_message && (
                    <div className="mt-2 text-xs text-slate-500">
                      {row.error_message}
                    </div>
                  )}
                  <div className="mt-2 text-xs text-slate-500 truncate">
                    <a
                      href={row.source_url}
                      target="_blank"
                      rel="noreferrer"
                      className="hover:text-gold-400"
                      title={row.source_url}
                    >
                      {fileName(row.source_url)}
                    </a>
                    {row.link_text && (
                      <span>
                        {" "}
                        &mdash; linked as &ldquo;{row.link_text}&rdquo;
                      </span>
                    )}
                  </div>
                </div>
                <div className="flex flex-col gap-2 shrink-0">
                  <a
                    href={row.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="px-3 py-1.5 rounded-lg text-sm text-center bg-slate-700 text-slate-100 hover:bg-slate-600"
                  >
                    Open PDF
                  </a>
                  {row.needs_review && (
                    <button
                      disabled={busy === row.id}
                      onClick={() => act(row, "mark-reviewed")}
                      title="The flags on this card are checked and fine. They stay cleared through later replays; a new flag still asks."
                      className="px-3 py-1.5 rounded-lg text-sm bg-emerald-600/60 text-white hover:bg-emerald-600 disabled:opacity-50"
                    >
                      Mark reviewed
                    </button>
                  )}
                  {row.status !== "queued" && row.status !== "processed" && (
                    <button
                      disabled={busy === row.id}
                      onClick={() => act(row, "requeue")}
                      className="px-3 py-1.5 rounded-lg text-sm bg-blue-600/70 text-white hover:bg-blue-600 disabled:opacity-50"
                    >
                      Requeue
                    </button>
                  )}
                  {row.status !== "rejected" && (
                    <button
                      disabled={busy === row.id}
                      onClick={() => act(row, "reject")}
                      className="px-3 py-1.5 rounded-lg text-sm bg-red-600/60 text-white hover:bg-red-600 disabled:opacity-50"
                    >
                      Reject
                    </button>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
