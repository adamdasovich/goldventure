"use client";

import React, { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { authorizedFetch } from "@/lib/api";
import {
  JOB_STATUSES,
  QUEUE_KINDS,
  capacityLine,
  fileName,
  formatDateOnly,
  type GpuNoCapacity,
} from "@/lib/reportFlags";
import { ReasonDialog } from "./ReasonDialog";

interface SourceFlag {
  flag_id: number;
  news_title: string;
  news_url: string;
  news_date: string | null;
  project_name: string;
  document_category: string;
  hunt_status: string;
  review_notes: string;
  auto_queued: boolean;
}

// A row of GET /document-queue/.
interface QueueJob {
  id: number;
  url: string;
  document_type: string;
  company_name: string;
  project_name: string;
  status: string;
  progress_message: string;
  error_message: string;
  chunks_created: number;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  created_by: string | null;
  source_flag: SourceFlag | null;
}

function statusBadge(status: string): string {
  switch (status) {
    case "pending":
      return "bg-amber-500/20 text-amber-300";
    case "processing":
      return "bg-blue-500/20 text-blue-300";
    case "completed":
      return "bg-emerald-500/20 text-emerald-300";
    case "failed":
      return "bg-red-500/20 text-red-300";
    case "cancelled":
      return "bg-slate-600/40 text-slate-300";
    default:
      return "bg-slate-600/30 text-slate-300";
  }
}

interface JobQueueProps {
  /** A job was cancelled: its flag, if it had one, is back in To do. */
  onChanged: () => void;
  onNotice: (notice: string) => void;
}

/**
 * The Queue tab: documents waiting for, on or through the GPU pipeline, what
 * put each one there, and Cancel for a job the GPU has not claimed.
 */
export function JobQueue({ onChanged, onNotice }: JobQueueProps) {
  const [kind, setKind] = useState("technical");
  const [status, setStatus] = useState("pending");
  const [version, setVersion] = useState(0);
  // What was asked for and what came back, kept together: a list is shown
  // only under the filters it answers.
  const [loaded, setLoaded] = useState<{
    key: string;
    jobs: QueueJob[];
    counts: Record<string, number>;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The GPU provider refusing machines, as of the last load of the list.
  const [noCapacity, setNoCapacity] = useState<GpuNoCapacity | null>(null);
  const [cancelTarget, setCancelTarget] = useState<QueueJob | null>(null);
  const [cancelError, setCancelError] = useState<string | undefined>();

  const key = `${kind}/${status}/${version}`;

  useEffect(() => {
    let live = true;
    Promise.all([
      authorizedFetch(`/document-queue/?status=${status}&source=${kind}`),
      authorizedFetch(`/document-queue/counts/?source=${kind}`).catch(
        () => null,
      ),
      // Why pending jobs wait, when the orchestrator has said. Neither this
      // nor the counts may hide the list.
      authorizedFetch("/document-queue/gpu-status/").catch(() => null),
    ])
      .then(async ([jobsRes, countsRes, gpuRes]) => {
        if (!jobsRes.ok)
          throw new Error(`Could not load the queue (${jobsRes.status})`);
        const jobs = await jobsRes.json();
        const counts =
          countsRes && countsRes.ok
            ? await countsRes.json().catch(() => ({}))
            : {};
        const gpu =
          gpuRes && gpuRes.ok ? await gpuRes.json().catch(() => ({})) : {};
        if (!live) return;
        setLoaded({ key, jobs: Array.isArray(jobs) ? jobs : [], counts });
        setNoCapacity(gpu.no_capacity || null);
        setError(null);
      })
      .catch((e) => {
        if (live)
          setError((e instanceof Error && e.message) || "The request failed");
      });
    return () => {
      live = false;
    };
  }, [kind, status, key]);

  const loading = !error && loaded?.key !== key;
  const jobs = loaded?.key === key ? loaded.jobs : [];
  const counts = loaded?.counts ?? {};

  const cancel = async (reason: string) => {
    if (!cancelTarget) return;
    setCancelError(undefined);
    try {
      const res = await authorizedFetch(
        `/document-queue/${cancelTarget.id}/cancel/`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason }),
        },
      );
      // A non-JSON body (a proxy error page, say) would otherwise surface as
      // "Unexpected token <".
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        // 409: the worker claimed the job between the page loading and this
        // click. The list is read again so the job shows as it now is.
        setCancelError(
          data.error || `The job was not cancelled (${res.status})`,
        );
        setVersion((v) => v + 1);
        return;
      }
      const released = data.released_flag_ids?.length
        ? ` Flag #${data.released_flag_ids.join(", #")} is back in To do with its shortlist.`
        : "";
      onNotice(`Job #${cancelTarget.id} cancelled.${released}`);
      setCancelTarget(null);
      setVersion((v) => v + 1);
      onChanged();
    } catch (e) {
      setCancelError((e instanceof Error && e.message) || "The request failed");
    }
  };

  return (
    <div>
      <p className="text-sm text-slate-400 mb-4 max-w-3xl">
        The GPU runs the queue on Monday, Wednesday and Friday from 05:00
        Toronto time, or sooner once 10 jobs wait or one has waited 48 hours. A
        droplet costs about $1.57 an hour and a full NI 43-101 takes about three
        minutes once it starts. Only a pending job can be cancelled.
      </p>

      {capacityLine(noCapacity) && (
        <div
          className="bg-amber-500/10 border border-amber-500/50 rounded-lg p-4 mb-4 max-w-3xl"
          role="status"
          data-testid="gpu-no-capacity"
        >
          <p className="text-sm text-amber-200 break-words">
            {capacityLine(noCapacity)}
          </p>
        </div>
      )}

      <div className="mb-2 flex gap-2 flex-wrap">
        {QUEUE_KINDS.map((k) => (
          <button
            key={k.value}
            type="button"
            onClick={() => setKind(k.value)}
            aria-pressed={kind === k.value}
            className={`px-3 py-1.5 min-h-11 lg:min-h-0 rounded-lg text-sm transition-colors border ${
              kind === k.value
                ? "bg-slate-700 text-slate-100 border-slate-500"
                : "bg-slate-900 text-slate-400 border-slate-700 hover:bg-slate-800"
            }`}
          >
            {k.label}
          </button>
        ))}
      </div>
      <p className="text-xs text-slate-500 mb-4 max-w-3xl">
        {QUEUE_KINDS.find((k) => k.value === kind)?.hint}
      </p>

      <div className="mb-6 flex gap-2 flex-wrap">
        {JOB_STATUSES.map((s) => {
          // The counts endpoint keys the sum as "total"; a status with no
          // jobs is absent from the payload, so it reads 0, not blank.
          const n = s.value === "all" ? counts.total : (counts[s.value] ?? 0);
          return (
            <button
              key={s.value}
              type="button"
              onClick={() => setStatus(s.value)}
              aria-pressed={status === s.value}
              className={`px-3 py-1.5 min-h-11 lg:min-h-0 rounded-lg text-sm transition-colors ${
                status === s.value
                  ? "bg-gold-500 text-slate-900"
                  : "bg-slate-800 text-slate-400 hover:bg-slate-700"
              }`}
            >
              {s.label}
              {loaded && n !== undefined && (
                <span className="ml-2 opacity-70">{n}</span>
              )}
            </button>
          );
        })}
      </div>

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

      {!loading && !error && jobs.length === 0 && (
        <p className="text-center py-12 text-slate-400">
          No jobs in this state.
        </p>
      )}

      {!loading && !error && jobs.length > 0 && (
        <div className="space-y-4">
          {jobs.map((job) => (
            <article
              key={job.id}
              className="bg-slate-800/50 border border-slate-700 rounded-lg p-4 sm:p-5"
              data-testid="queue-job"
            >
              <div className="flex items-start justify-between gap-4 mb-3 flex-wrap">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-3 flex-wrap mb-1">
                    <h3 className="text-slate-100 font-semibold">
                      {job.company_name || "Unknown company"}
                    </h3>
                    <span className="text-xs text-slate-500">
                      Job #{job.id}
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded text-xs font-medium ${statusBadge(
                        job.status,
                      )}`}
                    >
                      {job.status}
                    </span>
                    <span className="px-2 py-0.5 rounded text-xs bg-slate-700 text-slate-300">
                      {job.document_type}
                    </span>
                    {job.source_flag?.auto_queued && (
                      <span className="px-2 py-0.5 rounded text-xs bg-purple-500/20 text-purple-300">
                        queued by the hunt
                      </span>
                    )}
                  </div>
                  <a
                    href={job.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-sm text-gold-400 hover:text-gold-300 break-all"
                  >
                    {fileName(job.url)}
                  </a>
                </div>
                {job.status === "pending" && (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      setCancelError(undefined);
                      setCancelTarget(job);
                    }}
                  >
                    Cancel
                  </Button>
                )}
              </div>

              {job.source_flag && (
                <div className="bg-slate-900/50 border border-slate-700 rounded p-3 mb-3">
                  <p className="text-xs uppercase tracking-wide text-slate-500 mb-1">
                    Why this is queued
                  </p>
                  <a
                    href={job.source_flag.news_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="block text-sm text-slate-300 hover:text-slate-100 break-words"
                  >
                    {job.source_flag.news_title}
                  </a>
                  <p className="text-xs text-slate-500 mt-1 break-words">
                    {[
                      `Flag #${job.source_flag.flag_id}`,
                      job.source_flag.news_date &&
                        `released ${formatDateOnly(job.source_flag.news_date)}`,
                      job.source_flag.project_name &&
                        `project ${job.source_flag.project_name}`,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                  {job.source_flag.review_notes && (
                    <p className="text-xs text-slate-500 mt-1 break-words whitespace-pre-line">
                      {job.source_flag.review_notes}
                    </p>
                  )}
                </div>
              )}

              <p className="text-xs text-slate-400 break-words">
                {[
                  `Queued ${new Date(job.created_at).toLocaleString()}`,
                  job.created_by && `by ${job.created_by}`,
                  job.started_at &&
                    `started ${new Date(job.started_at).toLocaleString()}`,
                  job.completed_at &&
                    `finished ${new Date(job.completed_at).toLocaleString()}`,
                  job.chunks_created > 0 && `${job.chunks_created} chunks`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
              {job.progress_message && (
                <p className="text-sm text-blue-300 mt-2 break-words">
                  {job.progress_message}
                </p>
              )}
              {job.error_message && (
                <p className="text-sm text-red-400 mt-2 break-words">
                  {job.error_message}
                </p>
              )}
            </article>
          ))}
        </div>
      )}

      {cancelTarget && (
        <ReasonDialog
          title="Cancel this job?"
          placeholder="e.g. wrong project, this is a presentation not a technical report"
          confirmLabel="Cancel job"
          busyLabel="Cancelling..."
          onConfirm={cancel}
          onClose={() => setCancelTarget(null)}
          error={cancelError}
        >
          <p>{fileName(cancelTarget.url)}</p>
          {cancelTarget.source_flag && (
            <p className="text-amber-300 mt-2">
              This document was queued from report flag #
              {cancelTarget.source_flag.flag_id}. Cancelling puts that flag back
              in To do with its shortlist, so the right report can still be
              submitted.
            </p>
          )}
        </ReasonDialog>
      )}
    </div>
  );
}
