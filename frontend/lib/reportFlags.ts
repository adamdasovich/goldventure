// The rules of /admin/news-flags-reports ("Technical Reports"), kept apart
// from its markup so they can be unit-tested (tests/unit/reportFlags.test.mjs).
// This file imports nothing.
//
// One page since 2026-12-07. Until then a report flag was listed on
// /admin/news-flags-reports (Submit / Dismiss, with none of the hunt's
// findings shown) and again on /admin/document-queue (Jev's pick, read-only,
// or Approve / Reject), and a decision took both pages.

// One entry of a flag's ranked shortlist (mcp_servers/report_hunter.py). The
// jev_* keys are written by core/report_decisions.annotate() on the candidate
// Jev picked and by core/report_queue.py when a pick is held, approved or
// rejected.
export interface HuntCandidate {
  url: string;
  text?: string;
  score?: number | null;
  score_reasons?: string[];
  size_mb?: number | null;
  jev_pick?: boolean;
  jev_confidence?: number;
  jev_verdict?: string;
  jev_rank?: number;
  jev_options?: number;
  jev_gates_passed?: string[];
  jev_existing_job?: number;
  approval_rejected?: boolean;
  approved_by?: string;
  approved_at?: string;
}

export interface FlagJob {
  id: number;
  status: string;
  document_type: string;
  progress_message: string;
  error_message: string;
  chunks_created: number;
  created_at: string;
  completed_at: string | null;
}

// A row of GET /news-flags-reports/.
export interface ReportFlag {
  id: number;
  company_id: number;
  company_name: string;
  company_website: string;
  news_title: string;
  news_url: string;
  news_date: string | null;
  detected_keywords: string[];
  status: string;
  flagged_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_notes: string;
  report_url: string;
  report_type: string;
  suggested_report_type?: string;
  document_category: string;
  project_name: string;
  hunt_status: string;
  hunt_attempts: number;
  last_hunt_at: string | null;
  next_hunt_at: string | null;
  expected_filing_by: string | null;
  candidates: HuntCandidate[];
  processing_job: FlagJob | null;
}

export const REPORT_TYPES: { value: string; label: string }[] = [
  { value: "ni43101", label: "NI 43-101 Technical Report" },
  { value: "pea", label: "Preliminary Economic Assessment (PEA)" },
  { value: "pfs", label: "Prefeasibility Study (PFS)" },
  { value: "dfs", label: "Definitive Feasibility Study (DFS)" },
  { value: "mre", label: "Mineral Resource Estimate (MRE)" },
  { value: "other", label: "Other Technical Report" },
];

// The page's tabs. "todo" is the default; the old /admin/document-queue
// address redirects to "queue".
export const TABS = ["todo", "none", "queue", "done"] as const;
export type Tab = (typeof TABS)[number];

export function tabFrom(value: string | null | undefined): Tab {
  return (TABS as readonly string[]).includes(value || "")
    ? (value as Tab)
    : "todo";
}

// Where a pending flag stands on the page:
//   approve   Jev's pick cleared every gate and waits for a yes or a no
//             (hunt_status awaiting_approval, or approved and not yet queued)
//   suggested the hunt has a shortlist; nothing on it was queued
//   unfound   nothing on file to suggest: the document is added by hand
//   none      the release does not announce a filed report (its own tab)
export type FlagGroup = "approve" | "suggested" | "unfound" | "none";

const HELD = ["awaiting_approval", "approved"];

// A candidate no longer on offer: rejected at approval (it stays on the
// stored shortlist, marked, so the hunt never proposes it again), superseded
// by a manual submit, or expired after three weeks with no decision.
export function isRetired(c: HuntCandidate): boolean {
  return (
    !!c.approval_rejected ||
    /^(rejected|superseded|expired)\b/.test(c.jev_verdict || "")
  );
}

// The shortlist as the page shows it: every entry still on offer, in the
// hunt's order.
export function offered(flag: ReportFlag): HuntCandidate[] {
  return (flag.candidates || []).filter(
    (c) => c && c.url && !c.approval_rejected,
  );
}

// The pick core/report_queue.hold_for_approval() recorded, for a flag that
// is held. An approved flag whose shortlist lost the marked entry is still
// held, on its report_url, so the approval can be acted on from the page.
export function heldPick(flag: ReportFlag): HuntCandidate | null {
  if (!HELD.includes(flag.hunt_status)) return null;
  const verdict =
    flag.hunt_status === "approved" ? "approved" : "awaiting approval";
  const marked = (flag.candidates || []).find(
    (c) => c.jev_pick && c.jev_verdict === verdict && !isRetired(c),
  );
  if (marked) return marked;
  if (flag.hunt_status === "approved" && flag.report_url)
    return { url: flag.report_url };
  return null;
}

export function groupOf(flag: ReportFlag): FlagGroup {
  if (flag.hunt_status === "not_expected") return "none";
  if (heldPick(flag)) return "approve";
  return offered(flag).length > 0 ? "suggested" : "unfound";
}

// A flag closed on a report whose job will never deliver it: the job failed,
// was cancelled, or is no longer on file. Nothing retries such a job, so the
// flag is reopened by hand (POST reopen), which is what the endpoint accepts
// (DEAD_JOB_STATUSES in core/views/news_report_flags.py).
export function canReopen(flag: ReportFlag): boolean {
  if (flag.status !== "reviewed_processed") return false;
  const job = flag.processing_job;
  return !job || job.status === "failed" || job.status === "cancelled";
}

export interface FlagGroups {
  approve: ReportFlag[];
  suggested: ReportFlag[];
  unfound: ReportFlag[];
  none: ReportFlag[];
}

export function groupFlags(flags: ReportFlag[]): FlagGroups {
  const out: FlagGroups = { approve: [], suggested: [], unfound: [], none: [] };
  for (const flag of flags) out[groupOf(flag)].push(flag);
  return out;
}

// annotate() writes "<verdict>: <reasons>" ('blocked: dated 2025-08, ...',
// 'low confidence: confidence 0.55 < 0.70', 'passed the gates, not queued:
// existing job ...'), or just 'queued'. A pending flag whose pick reads
// 'queued' had its job cancelled on the Queue tab, or was reopened after the
// job failed; either returns the flag with its shortlist.
export function splitVerdict(verdict: string | undefined): {
  kind: string;
  reason: string;
} {
  if (!verdict) return { kind: "", reason: "" };
  if (verdict === "queued")
    return {
      kind: "queued before",
      reason: "its job was cancelled or failed, and the flag came back",
    };
  const at = verdict.indexOf(": ");
  return at < 0
    ? { kind: verdict, reason: "" }
    : { kind: verdict.slice(0, at), reason: verdict.slice(at + 2) };
}

export function fileName(url: string): string {
  try {
    const path = new URL(url).pathname;
    return decodeURIComponent(path.split("/").filter(Boolean).pop() || url);
  } catch {
    return url;
  }
}

// A DateField arrives as 'YYYY-MM-DD'. new Date() reads that as UTC midnight,
// which is the previous evening in Toronto, so the date showed one day early.
// Built from its parts it is local midnight. A full timestamp keeps its zone.
export function formatDateOnly(s: string | null | undefined): string {
  if (!s) return "";
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  const date = m
    ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
    : new Date(s);
  return date.toLocaleDateString();
}

const CATEGORY: Record<string, string> = {
  filed: "Says the report is filed",
  results: "Announces results",
  forward: "Forward-looking",
};

// What the hunt read in the release and where its search stands, as the
// card's one grey line. Every part is a stored field; nothing is inferred.
export function huntLine(flag: ReportFlag): string[] {
  const parts: string[] = [];
  const category = CATEGORY[flag.document_category];
  if (category) {
    parts.push(
      flag.document_category === "results" && flag.expected_filing_by
        ? `${category}; report due by ${formatDateOnly(flag.expected_filing_by)}`
        : category,
    );
  }
  if (flag.project_name) parts.push(`Project: ${flag.project_name}`);
  const looks = `${flag.hunt_attempts} ${flag.hunt_attempts === 1 ? "search" : "searches"}`;
  switch (flag.hunt_status) {
    case "pending":
      parts.push("Not searched yet");
      break;
    case "found":
    case "not_found":
      parts.push(
        flag.next_hunt_at
          ? `${looks}; next on ${formatDateOnly(flag.next_hunt_at)}`
          : looks,
      );
      break;
    case "exhausted":
      parts.push(`The hunt has stopped looking (${looks})`);
      break;
    case "not_expected":
      parts.push("Not searched: no filed report is announced");
      break;
    default:
      break;
  }
  return parts;
}

// What Dismiss records. The first is the note typed, in three spellings, on
// about 160 of the 220 flags dismissed in the 90 days to 2026-12-07.
export const DISMISS_REASONS: { label: string; notes: string }[] = [
  { label: "Not a report", notes: "Not a technical report" },
  {
    label: "Duplicate",
    notes: "Duplicate: the report is already on file",
  },
];

export const NO_REPORT_NOTES =
  "No report expected: the release does not announce a filed report";

// The note stored when a shortlist entry is taken with "Use this".
export function shortlistNote(
  candidate: HuntCandidate,
  place: number,
  total: number,
): string {
  const jev = candidate.jev_pick
    ? `, Jev's pick${candidate.jev_verdict ? ` (${candidate.jev_verdict})` : ""}`
    : "";
  return `Taken from the hunt's shortlist: ${fileName(candidate.url)} (candidate ${place} of ${total}${jev})`;
}

// What process-report answered ("Use this", or the form). job_created is
// false when the flag closed on a job that already held the document.
export function submitNotice(
  flagId: number,
  data: {
    processing_job_id?: number;
    job_status?: string;
    job_created?: boolean;
  },
): string {
  const status = data.job_status || "pending";
  const job = `job #${data.processing_job_id}`;
  if (data.job_created !== false)
    return `Flag #${flagId}: queued as ${job}. It is on the Queue tab.`;
  if (status === "completed")
    return `Flag #${flagId}: closed on ${job}, which processed this document already. Nothing new was queued.`;
  return `Flag #${flagId}: closed on ${job} (${status}), which already holds this document.`;
}

// What approve-pick / reject-pick answered, told from the response and not
// from the button: 201 with the job when it was queued (or the flag closed
// on the job already holding the document), 200 with hunt_status 'approved'
// when it waits for the 04:00 hunt.
export function approvalNotice(
  flagId: number,
  rejected: boolean,
  data: {
    hunt_status?: string;
    processing_job_id?: number;
    job_status?: string;
    job_created?: boolean;
  },
): string {
  if (rejected)
    return `Flag #${flagId}: pick rejected. The flag stays in To do and that file is not proposed for it again.`;
  if (data.processing_job_id) {
    const job = `job #${data.processing_job_id} (${data.job_status || "pending"})`;
    return data.job_created === false
      ? `Flag #${flagId}: approved and closed on ${job}, which already holds the document. Nothing new was queued.`
      : `Flag #${flagId}: approved and queued as ${job}. It is on the Queue tab.`;
  }
  if (data.hunt_status === "approved")
    return `Flag #${flagId}: approved; the 04:00 ET hunt queues it.`;
  return `Flag #${flagId}: approved.`;
}

// Kinds of job the Queue tab can show (GET /document-queue/?source=).
export const QUEUE_KINDS: { value: string; label: string; hint: string }[] = [
  {
    value: "technical",
    label: "Technical reports",
    hint: "NI 43-101, PEA and technical report jobs, however they were queued.",
  },
  {
    value: "financial",
    label: "Financial filings",
    hint: "Annual reports, financial statements and MD&A queued by the nightly financial-document hunt.",
  },
  {
    value: "all",
    label: "Everything",
    hint: "The whole processing table: presentations, fact sheets, circulars and news-release PDFs as well.",
  },
];

export const JOB_STATUSES: { value: string; label: string }[] = [
  { value: "pending", label: "Pending" },
  { value: "processing", label: "Processing" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
  { value: "cancelled", label: "Cancelled" },
  { value: "all", label: "All" },
];

// The Queue tab's badge: technical-report jobs the GPU has yet to finish.
export function waitingJobs(counts: Record<string, number | string>): number {
  return Number(counts.pending || 0) + Number(counts.processing || 0);
}
