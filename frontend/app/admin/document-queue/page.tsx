"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";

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
  document: { id: number; title: string; document_type: string } | null;
}

// One entry of a report flag's ranked shortlist. The jev_* keys are written by
// core/report_decisions.annotate() on the candidate Jev picked when the regex
// gates blocked every candidate; jev_verdict says why it was not queued.
interface HuntCandidate {
  url: string;
  text?: string;
  size_mb?: number | null;
  jev_pick?: boolean;
  jev_confidence?: number;
  jev_verdict?: string;
  // Written by core/report_queue.hold_for_approval() on a pick held for
  // approval, and by reject_pick() on one a superuser turned down.
  jev_rank?: number;
  jev_options?: number;
  jev_gates_passed?: string[];
  jev_existing_job?: number;
  approval_rejected?: boolean;
  // Written by approve_pick(): the pick then waits, jev_verdict 'approved',
  // for the 04:00 ET hunt to queue it on the nightly droplet.
  approved_by?: string;
  approved_at?: string;
}

// The fields this page reads from GET /news-flags-reports/?status=pending.
interface PendingReportFlag {
  id: number;
  company_name: string;
  news_title: string;
  news_url: string;
  news_date: string | null;
  project_name: string;
  hunt_status: string;
  last_hunt_at: string | null;
  review_notes: string;
  report_url: string;
  candidates: HuntCandidate[];
}

interface JevPickRow {
  flag: PendingReportFlag;
  pick: HuntCandidate;
  rank: number;
}

// A DateField arrives as 'YYYY-MM-DD'. new Date() reads that as UTC midnight,
// which is the previous evening in Toronto, so the date showed one day early
// (2026-01-01 as 12/31/2025). Built from its parts it is local midnight. A
// full timestamp keeps its zone and goes through new Date() unchanged.
function formatDateOnly(s: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  const date = m
    ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
    : new Date(s);
  return date.toLocaleDateString();
}

// A candidate no longer on offer: rejected at approval (approval_rejected,
// verdict 'rejected by <user>'), superseded by a manual submit, or expired.
// reject_pick() leaves jev_pick on the entry it marks, so without this the
// document a superuser just turned down came straight back as a held pick.
function isRetired(c: HuntCandidate): boolean {
  return (
    !!c.approval_rejected ||
    /^(rejected|superseded|expired)\b/.test(c.jev_verdict || "")
  );
}

// Since 2026-09-29 a pick only Jev made (no candidate passed the regex gates)
// is not queued by the nightly hunt: it waits here for Approve or Reject.
function awaitingRows(flags: PendingReportFlag[]): JevPickRow[] {
  const rows: JevPickRow[] = [];
  for (const flag of flags) {
    if (flag.hunt_status !== "awaiting_approval") continue;
    const candidates = flag.candidates || [];
    const index = candidates.findIndex(
      (c) =>
        c.jev_pick && c.jev_verdict === "awaiting approval" && !isRetired(c),
    );
    if (index >= 0)
      rows.push({
        flag,
        pick: candidates[index],
        rank: candidates[index].jev_rank ?? index + 1,
      });
  }
  return rows;
}

// Picks a superuser approved without "Process now": the flag sits in
// 'approved' until the 04:00 ET hunt queues it on the nightly droplet. A flag
// whose shortlist lost the marked entry is still listed, on its report_url,
// so the approval can be withdrawn from here.
function approvedRows(flags: PendingReportFlag[]): JevPickRow[] {
  const rows: JevPickRow[] = [];
  for (const flag of flags) {
    if (flag.hunt_status !== "approved") continue;
    const candidates = flag.candidates || [];
    const index = candidates.findIndex(
      (c) => c.jev_pick && c.jev_verdict === "approved" && !isRetired(c),
    );
    if (index >= 0)
      rows.push({
        flag,
        pick: candidates[index],
        rank: candidates[index].jev_rank ?? index + 1,
      });
    else if (flag.report_url)
      rows.push({ flag, pick: { url: flag.report_url }, rank: 0 });
  }
  return rows;
}

// A copy of `record` without `key`: per-row state is dropped when a request
// starts or ends.
function without<T>(record: Record<number, T>, key: number): Record<number, T> {
  const next = { ...record };
  delete next[key];
  return next;
}

// The options Jev chose among. A document a superuser rejected at approval
// stays on the stored shortlist, marked, so the hunt never offers it again;
// it is not one of them. The entry being shown always counts, so the total
// can never read below its rank.
function offeredCount(
  candidates: HuntCandidate[],
  pick: HuntCandidate,
): number {
  return candidates.filter((c) => c === pick || !c.approval_rejected).length;
}

// Flags left 'found' whose shortlist carries a Jev pick: it chose a document
// but a gate, the confidence threshold or an existing-job check held it back.
// Elemes #117 (0.98, held only by the held-for-size gate) is the kind of row
// this exists for; until now the pick was visible only through the API.
// Flags awaiting approval or approved have their own sections above.
function jevPickRows(flags: PendingReportFlag[]): JevPickRow[] {
  const rows: JevPickRow[] = [];
  for (const flag of flags) {
    if (flag.hunt_status !== "found") continue;
    const candidates = flag.candidates || [];
    const index = candidates.findIndex((c) => c.jev_pick && !isRetired(c));
    if (index >= 0)
      rows.push({
        flag,
        pick: candidates[index],
        // Its place among the offered entries: rejected ones before it, if
        // any, do not count.
        rank: offeredCount(candidates.slice(0, index + 1), candidates[index]),
      });
  }
  return rows;
}

// annotate() writes "<verdict>: <reasons>" ('blocked: dated 2025-08, ...',
// 'low confidence: confidence 0.55 < 0.70', 'passed the gates, not queued:
// existing job ...'), or just 'queued'. A found flag reading 'queued' had its
// job cancelled by a reviewer, which returns the flag with its shortlist.
function splitVerdict(verdict: string | undefined): {
  kind: string;
  reason: string;
} {
  if (!verdict) return { kind: "no verdict", reason: "" };
  if (verdict === "queued")
    return {
      kind: "queued, then cancelled",
      reason: "A reviewer cancelled the job; the flag is back in review.",
    };
  const at = verdict.indexOf(": ");
  return at < 0
    ? { kind: verdict, reason: "" }
    : { kind: verdict.slice(0, at), reason: verdict.slice(at + 2) };
}

// "approve" and "process-now" both POST approve-pick, with process_now false
// or true; "reject" POSTs reject-pick.
type PickAction = "approve" | "process-now" | "reject";

// What the response says happened, told from its fields rather than from the
// button pressed: approve-pick answers 200 with hunt_status 'approved' when
// the pick is deferred to tonight's hunt, and 201 with the job when it was
// queued now, or closed on the job already holding the document.
function approvalNotice(
  flagId: number,
  action: PickAction,
  status: number,
  data: {
    hunt_status?: string;
    processing_job_id?: number;
    job_status?: string;
    job_created?: boolean;
  },
): string {
  if (action === "reject")
    return `Flag #${flagId}: pick rejected; the flag is back in review.`;
  if (data.processing_job_id) {
    const job = `job #${data.processing_job_id} (${data.job_status || "pending"})`;
    return data.job_created === false
      ? `Flag #${flagId}: pick approved and closed on ${job}, which already holds the document; nothing new was queued.`
      : `Flag #${flagId}: pick queued now as ${job}; a GPU droplet starts for it within a minute.`;
  }
  if (status === 200 || data.hunt_status === "approved")
    return `Flag #${flagId}: pick approved; it is queued with tonight's 04:00 ET hunt, not processed now.`;
  return `Flag #${flagId}: pick approved.`;
}

const SOURCE_TABS: { value: string; label: string; hint: string }[] = [
  {
    value: "technical",
    label: "Technical reports",
    hint: "NI 43-101, PEA and technical report jobs, however they were queued.",
  },
  {
    value: "flags",
    label: "From report flags",
    hint: "Only jobs still linked to a technical-report flag. A flag reopened after review clears that link, so its job drops out of this view even though the document is still queued.",
  },
  {
    value: "financial",
    label: "Financial filings",
    hint: "Annual reports, financial statements and MD&A queued by the nightly financial-document hunt.",
  },
  {
    value: "all",
    label: "All documents",
    hint: "The whole processing table, including every news-release PDF and corporate presentation the platform has processed.",
  },
];

const STATUS_TABS: { value: string; label: string }[] = [
  { value: "pending", label: "Pending" },
  { value: "processing", label: "Processing" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
  { value: "cancelled", label: "Cancelled" },
  { value: "all", label: "All" },
];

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

function fileName(url: string): string {
  try {
    const path = new URL(url).pathname;
    return decodeURIComponent(path.split("/").filter(Boolean).pop() || url);
  } catch {
    return url;
  }
}

export default function DocumentQueuePage() {
  const { user, accessToken } = useAuth();
  const [jobs, setJobs] = useState<QueueJob[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("pending");
  const [source, setSource] = useState("technical");
  const [cancelTarget, setCancelTarget] = useState<QueueJob | null>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [jevPicks, setJevPicks] = useState<JevPickRow[]>([]);
  const [awaiting, setAwaiting] = useState<JevPickRow[]>([]);
  const [approved, setApproved] = useState<JevPickRow[]>([]);
  // Per-row state for Approve / Process now / Reject: which request is in
  // flight, and the error the endpoint returned, shown on that row.
  const [pickBusy, setPickBusy] = useState<Record<number, PickAction>>({});
  const [pickErrors, setPickErrors] = useState<Record<number, string>>({});
  const [rejectTarget, setRejectTarget] = useState<JevPickRow | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  // Report-flag picks belong to the technical-report views only.
  const showJevPicks = source === "technical" || source === "flags";

  const apiBase = process.env.NEXT_PUBLIC_API_URL;
  // The admin layout renders this page only once the auth state has loaded,
  // so the token is already here; no header at all when it is missing.
  const authHeader = (): Record<string, string> =>
    accessToken ? { Authorization: `Bearer ${accessToken}` } : {};

  useEffect(() => {
    fetchJobs();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, source]);

  const fetchJobs = async () => {
    try {
      setLoading(true);
      setError(null);
      const [jobsRes, countsRes, flagsRes] = await Promise.all([
        fetch(
          `${apiBase}/document-queue/?status=${statusFilter}&source=${source}`,
          { headers: authHeader() },
        ),
        fetch(`${apiBase}/document-queue/counts/?source=${source}`, {
          headers: authHeader(),
        }),
        // Pending report flags carry their shortlist (about 77KB for the 50
        // pending on 2026-09-29). Fetched on every tab, because picks
        // awaiting approval are shown whichever tab is open. A failure here
        // must not hide the queue.
        fetch(`${apiBase}/news-flags-reports/?status=pending`, {
          headers: authHeader(),
        }).catch(() => null),
      ]);
      if (!jobsRes.ok) throw new Error("Failed to load the document queue");
      setJobs(await jobsRes.json());
      if (countsRes.ok) setCounts(await countsRes.json());
      const flags: PendingReportFlag[] =
        flagsRes && flagsRes.ok ? await flagsRes.json().catch(() => []) : [];
      setJevPicks(
        Array.isArray(flags) && showJevPicks ? jevPickRows(flags) : [],
      );
      setAwaiting(Array.isArray(flags) ? awaitingRows(flags) : []);
      setApproved(Array.isArray(flags) ? approvedRows(flags) : []);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const confirmCancel = async () => {
    if (!cancelTarget) return;
    try {
      setSubmitting(true);
      const res = await fetch(
        `${apiBase}/document-queue/${cancelTarget.id}/cancel/`,
        {
          method: "POST",
          headers: { ...authHeader(), "Content-Type": "application/json" },
          body: JSON.stringify({ reason: cancelReason }),
        },
      );
      // A non-JSON body (a proxy error page, say) would otherwise surface as
      // "Unexpected token <", which tells the reviewer nothing.
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        // 409 means the worker claimed the job between the page loading and
        // this click. Close the dialog and refresh so the reviewer sees the
        // job's real status instead of a stale Pending they cannot cancel.
        setCancelTarget(null);
        setCancelReason("");
        fetchJobs();
        throw new Error(
          data.error || `Failed to cancel the job (${res.status})`,
        );
      }
      const released = data.released_flag_ids?.length
        ? ` Flag #${data.released_flag_ids.join(", #")} returned to review.`
        : "";
      setNotice(`Job #${cancelTarget.id} cancelled.${released}`);
      setCancelTarget(null);
      setCancelReason("");
      fetchJobs();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  // POST approve-pick / reject-pick on a flag awaiting approval (reject also
  // withdraws an approval). Approve alone answers 200 and the pick waits for
  // tonight's hunt; with process_now it answers 201 and the job is pending
  // below, or the flag closes on the job already holding the document. On
  // success the page reloads; on failure the endpoint's reason stays on the
  // row, and the page still reloads so the flag's notes show what was
  // recorded.
  const pickAction = async (
    flagId: number,
    action: PickAction,
    body: Record<string, string | boolean> = {},
  ): Promise<boolean> => {
    const endpoint = action === "reject" ? "reject-pick" : "approve-pick";
    if (endpoint === "approve-pick")
      body = { ...body, process_now: action === "process-now" };
    setPickBusy((b) => ({ ...b, [flagId]: action }));
    setPickErrors((errs) => without(errs, flagId));
    try {
      const res = await fetch(
        `${apiBase}/news-flags-reports/${flagId}/${endpoint}/`,
        {
          method: "POST",
          headers: { ...authHeader(), "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      // A non-JSON body (a proxy error page, say) would otherwise surface as
      // "Unexpected token <".
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setPickErrors((e) => ({
          ...e,
          [flagId]: data.error || `Request failed (${res.status})`,
        }));
        fetchJobs();
        return false;
      }
      setNotice(approvalNotice(flagId, action, res.status, data));
      fetchJobs();
      return true;
    } catch (e: unknown) {
      setPickErrors((errs) => ({
        ...errs,
        [flagId]: (e instanceof Error && e.message) || "Request failed",
      }));
      return false;
    } finally {
      setPickBusy((b) => without(b, flagId));
    }
  };

  const confirmReject = async () => {
    if (!rejectTarget) return;
    const ok = await pickAction(rejectTarget.flag.id, "reject", {
      reason: rejectReason,
    });
    if (ok) {
      setRejectTarget(null);
      setRejectReason("");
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

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-100 mb-2">
          Document Processing Queue
        </h1>
        <p className="text-slate-400">
          Documents waiting for the GPU pipeline. Each one boots a droplet at
          roughly $1.57/hr and a full NI 43-101 takes about half an hour, so a
          wrong document costs money and puts misleading chunks into the mining
          assistant. Cancel anything that does not belong before it is picked up
          &mdash; only pending jobs can be stopped.
        </p>
      </div>

      <div className="mb-4 flex gap-2 flex-wrap">
        {SOURCE_TABS.map((tab) => (
          <button
            key={tab.value}
            onClick={() => setSource(tab.value)}
            title={tab.hint}
            className={`px-3 py-1.5 rounded-lg text-sm transition-colors border ${
              source === tab.value
                ? "bg-slate-700 text-slate-100 border-slate-500"
                : "bg-slate-900 text-slate-400 border-slate-700 hover:bg-slate-800"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <p className="text-xs text-slate-500 mb-4 max-w-3xl">
        {SOURCE_TABS.find((t) => t.value === source)?.hint}
      </p>

      <div className="mb-6 flex gap-2 flex-wrap">
        {STATUS_TABS.map((tab) => (
          <button
            key={tab.value}
            onClick={() => setStatusFilter(tab.value)}
            className={`px-4 py-2 rounded-lg transition-colors ${
              statusFilter === tab.value
                ? "bg-gold-500 text-slate-900"
                : "bg-slate-800 text-slate-400 hover:bg-slate-700"
            }`}
          >
            {tab.label}
            {/* The counts endpoint keys the sum as "total"; a status that has
                no jobs is simply absent from the payload, so show 0 rather
                than nothing — an empty badge reads as "not loaded". */}
            {(() => {
              const n =
                tab.value === "all"
                  ? counts["total"]
                  : (counts[tab.value] ?? 0);
              return n !== undefined ? (
                <span className="ml-2 opacity-70">{n}</span>
              ) : null;
            })()}
          </button>
        ))}
      </div>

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

      {!loading && !error && awaiting.length > 0 && (
        <section className="mb-8">
          <h2 className="text-lg font-semibold text-slate-100 mb-1">
            Jev picks awaiting your approval ({awaiting.length})
          </h2>
          <p className="text-xs text-slate-500 mb-3 max-w-3xl">
            No candidate passed the regex gates, so Jev chose the document and
            the pick cleared every gate. It is not queued until you approve it.
            Approve holds it for tonight&apos;s hunt; Process now queues it for
            the GPU at once (either closes the flag on the job already holding
            it); Reject returns the flag to review, and that file is never
            proposed for this flag again.
          </p>
          <div className="space-y-3">
            {awaiting.map((row) => {
              const { flag, pick, rank } = row;
              const busy = pickBusy[flag.id];
              const rowError = pickErrors[flag.id];
              return (
                <div
                  key={flag.id}
                  className="bg-slate-800/50 border border-purple-500/40 rounded-lg p-4"
                >
                  <div className="flex items-start justify-between gap-4 flex-wrap">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-3 flex-wrap mb-1">
                        <span className="text-slate-100 font-semibold">
                          {flag.company_name}
                        </span>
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
                    <div className="flex flex-col items-end gap-1">
                      <div className="flex gap-2">
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={!!busy}
                          onClick={() => pickAction(flag.id, "approve")}
                        >
                          {busy === "approve" ? "Approving..." : "Approve"}
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={!!busy}
                          onClick={() => pickAction(flag.id, "process-now")}
                        >
                          {busy === "process-now"
                            ? "Queueing..."
                            : "Process now"}
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={!!busy}
                          onClick={() => {
                            setRejectTarget(row);
                            setRejectReason("");
                          }}
                        >
                          Reject
                        </Button>
                      </div>
                      <p className="text-xs text-slate-500 max-w-sm text-right">
                        Approve queues it with tonight&apos;s 04:00 ET hunt so
                        it rides the nightly GPU droplet. Process now starts a
                        droplet for it right away (about $1.57 per hour, minimum
                        one hour).
                      </p>
                    </div>
                  </div>
                  <div className="bg-slate-900/50 border border-slate-700 rounded p-3 mt-3">
                    <div className="flex items-center gap-2 flex-wrap mb-1">
                      <span className="px-2 py-0.5 rounded text-xs bg-purple-500/20 text-purple-300">
                        Jev pick
                      </span>
                      {typeof pick.jev_confidence === "number" && (
                        <span className="text-xs text-slate-300">
                          confidence {pick.jev_confidence.toFixed(2)}
                        </span>
                      )}
                      <span className="text-xs text-slate-500">
                        candidate {rank} of{" "}
                        {pick.jev_options ??
                          offeredCount(flag.candidates || [], pick)}
                      </span>
                      {pick.size_mb ? (
                        <span className="text-xs text-slate-500">
                          {pick.size_mb.toFixed(1)} MB
                        </span>
                      ) : null}
                      {pick.jev_existing_job ? (
                        <span className="text-xs text-slate-500">
                          on file as job #{pick.jev_existing_job}
                        </span>
                      ) : null}
                    </div>
                    <a
                      href={pick.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-sm text-gold-400 hover:text-gold-300 break-all"
                    >
                      {fileName(pick.url)}
                    </a>
                    {pick.jev_gates_passed &&
                      pick.jev_gates_passed.length > 0 && (
                        <ul className="text-xs text-slate-400 mt-2 list-disc pl-5 space-y-0.5">
                          {pick.jev_gates_passed.map((gate) => (
                            <li key={gate} className="break-words">
                              {gate}
                            </li>
                          ))}
                        </ul>
                      )}
                  </div>
                  {flag.review_notes && (
                    <p className="text-xs text-slate-500 mt-2 break-words whitespace-pre-line">
                      {flag.review_notes}
                    </p>
                  )}
                  {rowError && (
                    <p className="text-sm text-red-400 mt-2 break-words">
                      {rowError}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {!loading && !error && approved.length > 0 && (
        <section className="mb-8">
          <h2 className="text-lg font-semibold text-slate-100 mb-1">
            Approved, queued for tonight&apos;s hunt ({approved.length})
          </h2>
          <p className="text-xs text-slate-500 mb-3 max-w-3xl">
            The 04:00 ET hunt queues these on the nightly GPU droplet. Process
            now starts a droplet for one right away (about $1.57 per hour,
            minimum one hour); Reject withdraws the approval and returns the
            flag to review, and that file is never proposed for it again.
          </p>
          <div className="space-y-3">
            {approved.map((row) => {
              const { flag, pick } = row;
              const busy = pickBusy[flag.id];
              const rowError = pickErrors[flag.id];
              return (
                <div
                  key={flag.id}
                  className="bg-slate-800/50 border border-emerald-500/40 rounded-lg p-4"
                >
                  <div className="flex items-start justify-between gap-4 flex-wrap">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-3 flex-wrap mb-1">
                        <span className="text-slate-100 font-semibold">
                          {flag.company_name}
                        </span>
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
                    <div className="flex gap-2">
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={!!busy}
                        onClick={() => pickAction(flag.id, "process-now")}
                      >
                        {busy === "process-now" ? "Queueing..." : "Process now"}
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={!!busy}
                        onClick={() => {
                          setRejectTarget(row);
                          setRejectReason("");
                        }}
                      >
                        Reject
                      </Button>
                    </div>
                  </div>
                  <div className="bg-slate-900/50 border border-slate-700 rounded p-3 mt-3">
                    <div className="flex items-center gap-2 flex-wrap mb-1">
                      <span className="px-2 py-0.5 rounded text-xs bg-emerald-500/20 text-emerald-300">
                        approved
                      </span>
                      {pick.approved_by && (
                        <span className="text-xs text-slate-400">
                          by {pick.approved_by}
                          {pick.approved_at
                            ? ` on ${new Date(pick.approved_at).toLocaleString()}`
                            : ""}
                        </span>
                      )}
                      {typeof pick.jev_confidence === "number" && (
                        <span className="text-xs text-slate-300">
                          confidence {pick.jev_confidence.toFixed(2)}
                        </span>
                      )}
                      {pick.size_mb ? (
                        <span className="text-xs text-slate-500">
                          {pick.size_mb.toFixed(1)} MB
                        </span>
                      ) : null}
                      {pick.jev_existing_job ? (
                        <span className="text-xs text-slate-500">
                          on file as job #{pick.jev_existing_job}
                        </span>
                      ) : null}
                    </div>
                    <a
                      href={pick.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-sm text-gold-400 hover:text-gold-300 break-all"
                    >
                      {fileName(pick.url)}
                    </a>
                  </div>
                  {rowError && (
                    <p className="text-sm text-red-400 mt-2 break-words">
                      {rowError}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {!loading && !error && showJevPicks && jevPicks.length > 0 && (
        <section className="mb-8">
          <h2 className="text-lg font-semibold text-slate-100 mb-1">
            Jev picks held for review ({jevPicks.length})
          </h2>
          <p className="text-xs text-slate-500 mb-3 max-w-3xl">
            Flags the report hunt left for a person although Jev chose a
            document: the pick fell below the confidence threshold, failed a
            gate, or matched a job another flag holds. Submit or dismiss them on
            the{" "}
            <Link
              href="/admin/news-flags-reports"
              className="text-gold-400 hover:text-gold-300"
            >
              report flags page
            </Link>
            .
          </p>
          <div className="space-y-3">
            {jevPicks.map(({ flag, pick, rank }) => {
              const verdict = splitVerdict(pick.jev_verdict);
              return (
                <div
                  key={flag.id}
                  className="bg-slate-800/50 border border-slate-700 rounded-lg p-4"
                >
                  <div className="flex items-center gap-3 flex-wrap mb-1">
                    <span className="text-slate-100 font-semibold">
                      {flag.company_name}
                    </span>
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
                    className="block text-sm text-slate-300 hover:text-slate-100 break-words mb-3"
                  >
                    {flag.news_title}
                  </a>
                  <div className="bg-slate-900/50 border border-slate-700 rounded p-3">
                    <div className="flex items-center gap-2 flex-wrap mb-1">
                      <span className="px-2 py-0.5 rounded text-xs bg-purple-500/20 text-purple-300">
                        Jev pick
                      </span>
                      {typeof pick.jev_confidence === "number" && (
                        <span className="text-xs text-slate-300">
                          confidence {pick.jev_confidence.toFixed(2)}
                        </span>
                      )}
                      <span className="text-xs text-slate-500">
                        candidate {rank} of{" "}
                        {offeredCount(flag.candidates || [], pick)}
                      </span>
                      {pick.size_mb ? (
                        <span className="text-xs text-slate-500">
                          {pick.size_mb.toFixed(1)} MB
                        </span>
                      ) : null}
                    </div>
                    <a
                      href={pick.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-sm text-gold-400 hover:text-gold-300 break-all"
                    >
                      {fileName(pick.url)}
                    </a>
                    <p className="text-xs mt-2 break-words">
                      <span className="text-amber-300">{verdict.kind}</span>
                      {verdict.reason && (
                        <span className="text-slate-400">
                          {": "}
                          {verdict.reason}
                        </span>
                      )}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {!loading && !error && jobs.length === 0 && (
        <div className="text-center py-12">
          <p className="text-slate-400">No jobs in this state.</p>
        </div>
      )}

      {!loading && !error && jobs.length > 0 && (
        <div className="space-y-4">
          {jobs.map((job) => (
            <div
              key={job.id}
              className="bg-slate-800/50 border border-slate-700 rounded-lg p-6"
            >
              <div className="flex items-start justify-between gap-4 mb-4">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-3 flex-wrap mb-2">
                    <h3 className="text-lg font-semibold text-slate-100">
                      {job.company_name || "Unknown company"}
                    </h3>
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
                        auto-queued
                      </span>
                    )}
                  </div>

                  <p className="text-slate-300 break-words mb-1">
                    {fileName(job.url)}
                  </p>
                  <a
                    href={job.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-sm text-gold-400 hover:text-gold-300 break-all"
                  >
                    View document &rarr;
                  </a>
                </div>

                {job.status === "pending" && (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      setCancelTarget(job);
                      setCancelReason("");
                    }}
                  >
                    Cancel
                  </Button>
                )}
              </div>

              {job.source_flag && (
                <div className="bg-slate-900/50 border border-slate-700 rounded p-4 mb-3">
                  <p className="text-xs uppercase tracking-wide text-slate-500 mb-2">
                    Why this is queued
                  </p>
                  <p className="text-sm text-slate-300 mb-2">
                    {job.source_flag.news_title}
                  </p>
                  <div className="flex flex-wrap gap-3 text-xs text-slate-400 mb-2">
                    {job.source_flag.project_name && (
                      <span>
                        Project:{" "}
                        <span className="text-slate-300">
                          {job.source_flag.project_name}
                        </span>
                      </span>
                    )}
                    {job.source_flag.document_category && (
                      <span>Category: {job.source_flag.document_category}</span>
                    )}
                    {job.source_flag.news_date && (
                      <span>
                        Announced: {formatDateOnly(job.source_flag.news_date)}
                      </span>
                    )}
                  </div>
                  {job.source_flag.review_notes && (
                    <p className="text-xs text-slate-500 break-words">
                      {job.source_flag.review_notes}
                    </p>
                  )}
                  <a
                    href={job.source_flag.news_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs text-gold-400 hover:text-gold-300"
                  >
                    Open the announcement &rarr;
                  </a>
                </div>
              )}

              <div className="flex flex-wrap gap-4 text-sm text-slate-400">
                <span>Queued: {new Date(job.created_at).toLocaleString()}</span>
                {job.started_at && (
                  <span>
                    Started: {new Date(job.started_at).toLocaleString()}
                  </span>
                )}
                {job.completed_at && (
                  <span>
                    Finished: {new Date(job.completed_at).toLocaleString()}
                  </span>
                )}
                {job.chunks_created > 0 && (
                  <span>{job.chunks_created} chunks</span>
                )}
                {job.created_by && <span>By: {job.created_by}</span>}
              </div>

              {job.progress_message && (
                <p className="text-sm text-blue-300 mt-2">
                  {job.progress_message}
                </p>
              )}
              {job.error_message && (
                <p className="text-sm text-red-400 mt-2 break-words">
                  {job.error_message}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {cancelTarget && (
        <div className="fixed inset-0 bg-black/60 flex items-center justify-center p-4 z-50">
          <div className="bg-slate-800 border border-slate-700 rounded-lg p-6 w-full max-w-lg max-h-[90vh] overflow-y-auto">
            <h2 className="text-xl font-bold text-slate-100 mb-2">
              Cancel this job?
            </h2>
            <p className="text-sm text-slate-400 mb-4 break-words">
              {fileName(cancelTarget.url)}
            </p>
            {cancelTarget.source_flag && (
              <p className="text-sm text-amber-300 mb-4">
                This document was queued from a technical-report flag.
                Cancelling returns that flag to the review queue with its
                candidate list intact, so the correct report can still be
                submitted.
              </p>
            )}
            <label className="block text-sm text-slate-400 mb-2">
              Reason (optional)
            </label>
            <textarea
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
              rows={3}
              placeholder="e.g. wrong project, this is a presentation not a technical report"
              className="w-full bg-slate-900 border border-slate-700 rounded px-3 py-2 text-slate-200 mb-4"
            />
            <div className="flex gap-2 justify-end">
              <Button
                variant="secondary"
                onClick={() => setCancelTarget(null)}
                disabled={submitting}
              >
                Keep it
              </Button>
              <Button
                variant="primary"
                onClick={confirmCancel}
                disabled={submitting}
              >
                {submitting ? "Cancelling..." : "Cancel job"}
              </Button>
            </div>
          </div>
        </div>
      )}

      {rejectTarget && (
        <div className="fixed inset-0 bg-black/60 flex items-center justify-center p-4 z-50">
          <div className="bg-slate-800 border border-slate-700 rounded-lg p-6 w-full max-w-lg max-h-[90vh] overflow-y-auto">
            <h2 className="text-xl font-bold text-slate-100 mb-2">
              Reject Jev&apos;s pick?
            </h2>
            <p className="text-sm text-slate-400 mb-2 break-words">
              {fileName(rejectTarget.pick.url)}
            </p>
            <p className="text-sm text-amber-300 mb-4">
              {rejectTarget.flag.hunt_status === "approved"
                ? "This withdraws the approval before tonight's hunt queues it. "
                : ""}
              Flag #{rejectTarget.flag.id} goes back to review with its other
              candidates, and this file is never proposed for it again. Nothing
              is queued.
            </p>
            <label className="block text-sm text-slate-400 mb-2">
              Reason (optional)
            </label>
            <textarea
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              rows={3}
              placeholder="e.g. the project's older report, not the one this release announces"
              className="w-full bg-slate-900 border border-slate-700 rounded px-3 py-2 text-slate-200 mb-4"
            />
            {pickErrors[rejectTarget.flag.id] && (
              <p className="text-sm text-red-400 mb-4 break-words">
                {pickErrors[rejectTarget.flag.id]}
              </p>
            )}
            <div className="flex gap-2 justify-end">
              <Button
                variant="secondary"
                onClick={() => setRejectTarget(null)}
                disabled={!!pickBusy[rejectTarget.flag.id]}
              >
                Keep it
              </Button>
              <Button
                variant="primary"
                onClick={confirmReject}
                disabled={!!pickBusy[rejectTarget.flag.id]}
              >
                {pickBusy[rejectTarget.flag.id] === "reject"
                  ? "Rejecting..."
                  : "Reject pick"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
