"use client";

import React, { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { authorizedFetch } from "@/lib/api";
import {
  canReopen,
  fileName,
  formatDateOnly,
  type ReportFlag,
} from "@/lib/reportFlags";

// The newest decisions; "Show all" asks for the rest.
const FIRST_PAGE = 100;

type View = "queued" | "stuck" | "dismissed";

const STATUS: Record<Exclude<View, "stuck">, string> = {
  queued: "reviewed_processed",
  dismissed: "reviewed_false_positive",
};

function jobBadge(status: string): string {
  switch (status) {
    case "pending":
      return "bg-amber-500/20 text-amber-300";
    case "processing":
      return "bg-blue-500/20 text-blue-300";
    case "completed":
      return "bg-emerald-500/20 text-emerald-300";
    case "failed":
      return "bg-red-500/20 text-red-300";
    default:
      return "bg-slate-600/30 text-slate-300";
  }
}

interface DoneListProps {
  /** Flags closed on a job that failed, was cancelled or is gone (the page
   *  loads them for the tab's count); null until they arrive. */
  stuck: ReportFlag[] | null;
  /** A flag was reopened: `notice` says so, and the page reads its lists again. */
  onReopened: (notice: string) => void;
}

/**
 * The Done tab: flags that were decided, newest decision first. A flag that
 * closed on a report shows what became of its job, and one whose job will
 * never deliver the report can be put back in To do.
 */
export function DoneList({ stuck, onReopened }: DoneListProps) {
  const [view, setView] = useState<View>("queued");
  const [all, setAll] = useState(false);
  const [version, setVersion] = useState(0);
  const [loaded, setLoaded] = useState<{
    key: string;
    flags: ReportFlag[];
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({});

  const key = `${view}/${all ? "all" : FIRST_PAGE}/${version}`;

  useEffect(() => {
    // The "Job failed" view is the page's own list.
    if (view === "stuck") return;
    let live = true;
    const limit = all ? "" : `&limit=${FIRST_PAGE}`;
    authorizedFetch(`/news-flags-reports/?status=${STATUS[view]}${limit}`)
      .then(async (res) => {
        if (!res.ok)
          throw new Error(`Could not load the flags (${res.status})`);
        const rows = await res.json();
        if (!live) return;
        setLoaded({ key, flags: Array.isArray(rows) ? rows : [] });
        setError(null);
      })
      .catch((e) => {
        if (live)
          setError((e instanceof Error && e.message) || "The request failed");
      });
    return () => {
      live = false;
    };
  }, [view, all, key]);

  const listed = view === "stuck";
  const loading = listed ? stuck === null : !error && loaded?.key !== key;
  const flags = listed ? stuck || [] : loaded?.key === key ? loaded.flags : [];
  const shownError = listed ? null : error;

  const reopen = async (flag: ReportFlag) => {
    setBusy(flag.id);
    setRowErrors((errs) => {
      const next = { ...errs };
      delete next[flag.id];
      return next;
    });
    try {
      const res = await authorizedFetch(
        `/news-flags-reports/${flag.id}/reopen/`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        },
      );
      // A non-JSON body (a proxy error page, say) would otherwise surface as
      // "Unexpected token <".
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setRowErrors((errs) => ({
          ...errs,
          [flag.id]: data.error || `The flag was not reopened (${res.status})`,
        }));
        return;
      }
      onReopened(
        `Flag #${flag.id} reopened: ${flag.company_name} is back in To do.`,
      );
      setVersion((v) => v + 1);
    } catch (e) {
      setRowErrors((errs) => ({
        ...errs,
        [flag.id]: (e instanceof Error && e.message) || "The request failed",
      }));
    } finally {
      setBusy(null);
    }
  };

  const views: { value: View; label: string; count?: number }[] = [
    { value: "queued", label: "Report queued" },
    { value: "stuck", label: "Job failed", count: stuck?.length },
    { value: "dismissed", label: "Dismissed" },
  ];

  return (
    <div>
      <div className="mb-3 flex gap-2 flex-wrap">
        {views.map((v) => (
          <button
            key={v.value}
            type="button"
            onClick={() => {
              setView(v.value);
              setAll(false);
            }}
            aria-pressed={view === v.value}
            className={`px-3 py-1.5 min-h-11 lg:min-h-0 rounded-lg text-sm transition-colors border ${
              view === v.value
                ? "bg-slate-700 text-slate-100 border-slate-500"
                : "bg-slate-900 text-slate-400 border-slate-700 hover:bg-slate-800"
            }`}
          >
            {v.label}
            {v.count !== undefined && (
              <span
                className={`ml-2 ${v.count > 0 ? "text-red-300" : "opacity-70"}`}
              >
                {v.count}
              </span>
            )}
          </button>
        ))}
      </div>
      <p className="text-xs text-slate-500 mb-6 max-w-3xl">
        {view === "stuck"
          ? "Flags closed on a report the GPU never delivered: the job failed, was cancelled, or is no longer on file. Nothing retries such a job. Reopen puts the flag back in To do with its shortlist, where the report can be queued again or uploaded."
          : view === "queued"
            ? "Flags closed on a report, newest decision first, with what became of each job."
            : "Flags dismissed as not announcing a report to queue, newest decision first."}
      </p>

      {shownError && (
        <div className="bg-red-500/10 border border-red-500/50 rounded-lg p-4 mb-6">
          <p className="text-red-400">{shownError}</p>
        </div>
      )}

      {loading && (
        <div className="text-center py-12">
          <div className="animate-spin w-8 h-8 border-2 border-gold-500 border-t-transparent rounded-full mx-auto" />
        </div>
      )}

      {!loading && !shownError && flags.length === 0 && (
        <p className="text-center py-12 text-slate-400">
          {view === "stuck"
            ? "No flag is closed on a failed job."
            : "Nothing here yet."}
        </p>
      )}

      {!loading && !shownError && flags.length > 0 && (
        <div className="space-y-3">
          {flags.map((flag) => {
            const job = flag.processing_job;
            const reopenable = canReopen(flag);
            return (
              <article
                key={flag.id}
                className={`bg-slate-800/50 border rounded-lg p-4 ${
                  reopenable ? "border-red-500/40" : "border-slate-700"
                }`}
                data-testid="done-flag"
                data-flag={flag.id}
              >
                <div className="flex items-start justify-between gap-4 flex-wrap">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-baseline gap-3 flex-wrap mb-1">
                      <h3 className="text-slate-100 font-semibold">
                        {flag.company_name}
                      </h3>
                      <span className="text-xs text-slate-500">
                        Flag #{flag.id}
                      </span>
                      {flag.news_date && (
                        <span className="text-xs text-slate-500">
                          {formatDateOnly(flag.news_date)}
                        </span>
                      )}
                    </div>
                    <a
                      href={flag.news_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="block text-sm text-slate-300 hover:text-slate-100 break-words"
                    >
                      {flag.news_title}
                    </a>
                  </div>
                  {reopenable && (
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy !== null}
                      onClick={() => reopen(flag)}
                    >
                      {busy === flag.id ? "Reopening..." : "Reopen"}
                    </Button>
                  )}
                </div>
                <p className="text-xs text-slate-400 mt-2">
                  {flag.status === "reviewed_processed"
                    ? "Queued"
                    : "Dismissed"}{" "}
                  by {flag.reviewed_by || "the nightly hunt"}
                  {flag.reviewed_at
                    ? ` on ${new Date(flag.reviewed_at).toLocaleDateString()}`
                    : ""}
                </p>
                {flag.review_notes && (
                  <p className="text-xs text-slate-500 mt-1 break-words whitespace-pre-line">
                    {flag.review_notes}
                  </p>
                )}
                {flag.status === "reviewed_processed" && (
                  <div className="mt-3 pt-3 border-t border-slate-700">
                    {job ? (
                      <>
                        <p className="text-sm text-slate-400">
                          Job #{job.id}
                          <span
                            className={`ml-2 inline-block px-2 py-0.5 rounded text-xs ${jobBadge(
                              job.status,
                            )}`}
                          >
                            {job.status}
                          </span>
                          {job.status === "completed" && (
                            <span className="ml-2 text-xs text-slate-500">
                              {job.chunks_created} chunks
                            </span>
                          )}
                        </p>
                        {job.status !== "completed" && job.progress_message && (
                          <p className="text-xs text-slate-500 mt-1 break-words">
                            {job.progress_message}
                          </p>
                        )}
                        {job.error_message && (
                          <p className="text-xs text-red-400 mt-1 break-words">
                            {job.error_message}
                          </p>
                        )}
                      </>
                    ) : (
                      <p className="text-sm text-red-300">
                        The job this flag closed on is no longer on file.
                      </p>
                    )}
                  </div>
                )}
                {flag.report_url && (
                  <a
                    href={flag.report_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-block text-xs text-gold-400 hover:text-gold-300 break-all mt-2"
                  >
                    {fileName(flag.report_url)}
                  </a>
                )}
                {rowErrors[flag.id] && (
                  <p
                    className="text-sm text-red-400 mt-2 break-words"
                    role="alert"
                  >
                    {rowErrors[flag.id]}
                  </p>
                )}
              </article>
            );
          })}
        </div>
      )}

      {!loading &&
        !shownError &&
        !listed &&
        !all &&
        flags.length >= FIRST_PAGE && (
          <div className="text-center mt-6">
            <button
              type="button"
              onClick={() => setAll(true)}
              className="text-sm text-gold-400 hover:text-gold-300 min-h-11 px-3"
            >
              Showing the latest {FIRST_PAGE}. Show all
            </button>
          </div>
        )}
    </div>
  );
}
