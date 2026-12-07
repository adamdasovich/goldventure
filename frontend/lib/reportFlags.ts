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
  // score_candidate's reading of the file's date against the release's.
  vintage_blocked?: boolean;
  newest_date?: string | null;
  // Added by the list endpoint for pending flags (jobs_on_file): the job
  // that already holds this address, if any.
  on_file?: { job_id: number; status: string };
  // Added by the list endpoint for pending flags: why the hunt itself doubts
  // this row is the report (report_hunter.candidate_doubt), if it does.
  doubt?: string;
  // Added by the list endpoint for pending flags: the GPU worker would
  // refuse this address (core/gpu_fetch.py).
  unfetchable?: boolean;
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

// What the hunt read in the release, as the card's one grey line: how it
// classed the release, the project it matched, how often it has searched.
// Every part is a stored field. Where the search stands, and whether the
// flag needs a person, is standing()'s line under it.
export function huntLine(flag: ReportFlag): string[] {
  const parts: string[] = [];
  const category = CATEGORY[flag.document_category];
  if (category) parts.push(category);
  if (flag.project_name) parts.push(`Project: ${flag.project_name}`);
  if (flag.hunt_attempts > 0)
    parts.push(
      `${flag.hunt_attempts} ${flag.hunt_attempts === 1 ? "search" : "searches"}`,
    );
  return parts;
}

// Whether a pending flag needs a person now ("act") or not yet ("wait"),
// said outright on its card. The first build left this to be read off the
// grey line, and a shortlist with a "Use this" on every row read as reports
// awaiting approval: on 2026-12-07 the owner asked what "Use this" would do
// on the first row of a flag whose report was not due for two months, a
// different project's report from ten months before the release.
//
// What each line rests on (core/tasks.py hunt_technical_reports_task): the
// hunt searches a flag while hunt_status is pending / found / not_found, at
// next_hunt_at (04:00 ET runs), and marks it exhausted once
// expected_filing_by has passed (the release's date, 45 days to file under
// NI 43-101 s.4.2, 30 of grace) or after six searches; it never searches a
// not_expected or exhausted flag, nor one holding a pick. expected_filing_by
// is therefore "the hunt looks until", not the report's due date.
export interface Standing {
  kind: "act" | "wait";
  lead: string;
  text: string;
}

export function standing(flag: ReportFlag, now: Date = new Date()): Standing {
  if (heldPick(flag)) {
    return flag.hunt_status === "approved"
      ? {
          kind: "wait",
          lead: "Approved.",
          text: "The 04:00 ET hunt queues it. Process now queues it at once.",
        }
      : {
          kind: "act",
          lead: "Needs you.",
          text: "Approve Jev's pick, or say it is not the one.",
        };
  }
  if (flag.hunt_status === "not_expected")
    return {
      kind: "act",
      lead: "Needs you.",
      text: "The hunt does not search for this release. Dismiss it, or submit the report if there is one.",
    };
  if (flag.hunt_status === "exhausted")
    return {
      kind: "act",
      lead: "Needs you.",
      text: "The hunt has stopped looking. Queue the report or dismiss the flag.",
    };

  // Still searched. A next_hunt_at that has passed (or none) means the next
  // 04:00 run takes it.
  const next =
    flag.next_hunt_at && new Date(flag.next_hunt_at) > now
      ? `on ${formatDateOnly(flag.next_hunt_at)}`
      : "at its next run (04:00 ET)";
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(flag.expected_filing_by || "");
  const lastDay = m
    ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 23, 59, 59)
    : null;
  const until =
    lastDay && lastDay >= now
      ? ` and keeps looking until ${formatDateOnly(flag.expected_filing_by)}`
      : "";
  if (flag.hunt_status === "pending")
    return {
      kind: "wait",
      lead: "Nothing to do yet.",
      text: `The hunt has not searched for this one; it does ${next}.`,
    };
  if (flag.document_category === "results" && until)
    return {
      kind: "wait",
      lead: "Nothing to do yet.",
      text: `A report follows its results by up to 45 days. The hunt looks again ${next}${until}.`,
    };
  return {
    kind: "wait",
    lead: "The hunt is still looking.",
    text: `It searches again ${next}${until}. Leave it, or queue the report yourself if you have it.`,
  };
}

// A shortlist row the hunt dated well before the release ("dated 2026-02:
// older than a report for this release, never auto-queued"): another report
// from the same page, not the one the release announces. Drawn greyed.
// vintage_blocked alone is not it: the hunt also sets it on an undated file
// behind a release that files nothing, which is unknown, not older.
export function isOlderThanRelease(c: HuntCandidate): boolean {
  return !!c.vintage_blocked && !!c.newest_date;
}

// What a doubted row is labelled. The keys are candidate_doubt()'s.
const DOUBT_LABELS: Record<string, string> = {
  older: "older than the release",
  news: "a release, deck or financials",
  small: "too small for a report",
  unnamed: "not named as a report",
};

// The hunt's own doubt about a shortlist row, as the label the page greys it
// under, or null for a row left as a plain choice. The first row of a card
// is the highest score, not necessarily a report: on 2026-12-07 two press
// releases (one named after the report it announced, one 0.3 MB) and a 2022
// report for a 2026 release were queued from first rows that looked like
// any other. A greyed row can still be taken.
//
// Jev's pick is never greyed as "not named as a report": Jev read the
// document's place on the site, not only its name, and chose it
// ('FLV-REPORT-June-16-2023-FINAL.pdf' behind a link reading "here").
export function rowDoubt(
  c: HuntCandidate,
): { key: string; label: string } | null {
  // An answer from before the endpoint sent `doubt` still greys older rows.
  const key = c.doubt || (isOlderThanRelease(c) ? "older" : "");
  if (!key || !DOUBT_LABELS[key]) return null;
  if (key === "unnamed" && c.jev_pick) return null;
  return { key, label: DOUBT_LABELS[key] };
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

// How a message names the flag it is about: the company first, since that is
// what the reader was looking at; the number tells two cards of one company
// apart.
export function flagWho(flag: { company_name: string; id: number }): string {
  return `${flag.company_name}, flag #${flag.id}`;
}

// After a card leaves To do: the same company's other cards still there. Two
// releases often announce one report (the results, then the filing), their
// cards list the same PDFs, and when one leaves the other slides into its
// place: on 2026-12-07 that read as the click having done nothing.
export function siblingNote(
  flag: { id: number; company_id: number; company_name: string },
  pending: { id: number; company_id: number; hunt_status: string }[],
): string {
  const others = pending.filter(
    (f) =>
      f.company_id === flag.company_id &&
      f.id !== flag.id &&
      f.hunt_status !== "not_expected",
  );
  if (others.length === 0) return "";
  const ids = others.map((f) => `#${f.id}`).join(", ");
  return others.length === 1
    ? ` ${flag.company_name} has one more card in To do (flag ${ids}), for another release: it needs its own answer.`
    : ` ${flag.company_name} has ${others.length} more cards in To do (flags ${ids}), each for another release: each needs its own answer.`;
}

// A shortlist row whose address a job already holds (`on_file`, from the
// list endpoint): what "Use this" will do there, said before the click.
// Mirrors process-report: a completed, pending or processing job is reused
// and nothing is queued; a failed or cancelled one is queued again.
export function onFileLine(
  c: HuntCandidate,
): { label: string; text: string; tone: "done" | "busy" | "dead" } | null {
  const job = c.on_file;
  if (!job) return null;
  if (job.status === "completed")
    return {
      label: "already on file",
      text: `Processed as job #${job.job_id}. Use this closes the flag on that copy; nothing new is queued.`,
      tone: "done",
    };
  if (job.status === "failed" || job.status === "cancelled")
    return {
      label:
        job.status === "failed" ? "its job failed" : "its job was cancelled",
      text: `Job #${job.job_id} for this address ${job.status === "failed" ? "failed" : "was cancelled"}. Use this queues it again.`,
      tone: "dead",
    };
  return {
    label: "in the queue",
    text: `Job #${job.job_id} is ${job.status}. Use this closes the flag on it; nothing new is queued.`,
    tone: "busy",
  };
}

// A shortlist row whose address the GPU worker will not download: a viewer
// page on a file-sharing host, or a host it does not fetch from. Oreterra's
// report was linked as drive.google.com/file/d/<id>/view on 2026-12-07 and
// was queued from the card as it stood. The row says so, with the way round.
export function fetchLine(
  c: HuntCandidate,
): { label: string; text: string } | null {
  if (!c.unfetchable) return null;
  return {
    label: "the GPU cannot fetch this",
    text: "Not a direct PDF link: a web page, or a host the GPU does not download from. Open it, download the PDF, and upload it with Submit a URL or PDF.",
  };
}

// What process-report answered ("Use this", or the form). job_created is
// false when the flag closed on a job that already held the document. `who`
// is flagWho(); every message ends on where the card went.
export function submitNotice(
  who: string,
  data: {
    processing_job_id?: number;
    job_status?: string;
    job_created?: boolean;
  },
): string {
  const status = data.job_status || "pending";
  const job = `job #${data.processing_job_id}`;
  if (data.job_created !== false)
    return `${who}: queued for the GPU as ${job}. The card moved to Done.`;
  if (status === "completed")
    return `${who}: closed. This PDF was already processed (${job}), so nothing new was queued. The card moved to Done.`;
  // Waiting or running (a job that had failed reads pending here too:
  // process-report queues it again).
  return `${who}: closed on ${job} (${status}), which holds this PDF. The card moved to Done.`;
}

// What approve-pick / reject-pick answered, told from the response and not
// from the button: 201 with the job when it was queued (or the flag closed
// on the job already holding the document), 200 with hunt_status 'approved'
// when it waits for the 04:00 hunt.
export function approvalNotice(
  who: string,
  rejected: boolean,
  data: {
    hunt_status?: string;
    processing_job_id?: number;
    job_status?: string;
    job_created?: boolean;
  },
): string {
  if (rejected)
    return `${who}: pick rejected. The card stays in To do, and that file is not proposed for it again.`;
  if (data.processing_job_id) {
    const job = `job #${data.processing_job_id} (${data.job_status || "pending"})`;
    return data.job_created === false
      ? `${who}: approved and closed on ${job}, which already holds the PDF. Nothing new was queued. The card moved to Done.`
      : `${who}: approved and queued for the GPU as ${job}. The card moved to Done.`;
  }
  if (data.hunt_status === "approved")
    return `${who}: approved; the 04:00 ET hunt queues it.`;
  return `${who}: approved.`;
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

// GET /document-queue/gpu-status/ `no_capacity`: the orchestrator's record of
// DigitalOcean refusing every GPU size (core/gpu_status.py), while it lasts.
export interface GpuNoCapacity {
  since: string;
  last_attempt: string;
  attempts: number;
}

// An instant on the reader's own clock: the time, with the day when that is
// not today.
function clockTime(iso: string, now: Date): string {
  const d = new Date(iso);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return time;
  const day = d.toLocaleDateString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
  return `${day} at ${time}`;
}

// Why pending jobs are not running, over the Queue tab's list. On 2026-12-07
// six reports sat "Pending" from 07:31 with nothing on the page to say that
// the provider had been refusing machines since 07:51.
export function capacityLine(
  status: GpuNoCapacity | null | undefined,
  now: Date = new Date(),
): string | null {
  if (!status || !status.since || !status.last_attempt) return null;
  if (
    Number.isNaN(new Date(status.since).getTime()) ||
    Number.isNaN(new Date(status.last_attempt).getTime())
  )
    return null;
  const tries = `${status.attempts} ${status.attempts === 1 ? "try" : "tries"}`;
  // "Refused every request", not "had none available": what is known is
  // what was asked. The asking pauses for 15 minutes after a job is queued
  // (the orchestrator waits for more), which is said, since "the last at"
  // then stands still.
  return `DigitalOcean has refused every request for a GPU machine since ${clockTime(status.since, now)} (${tries}, the last at ${clockTime(status.last_attempt, now)}). The system asks about once a minute; after a new job is queued it waits 15 minutes first. Jobs stay pending until a machine starts, and nothing is billed meanwhile.`;
}

// The Queue tab's badge: technical-report jobs the GPU has yet to finish.
export function waitingJobs(counts: Record<string, number | string>): number {
  return Number(counts.pending || 0) + Number(counts.processing || 0);
}
