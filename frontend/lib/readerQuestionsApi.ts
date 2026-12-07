/**
 * /admin/socrates-questions (2026-12-07): what the page's endpoints answer
 * with, their addresses, and the words the page prints for their codes.
 * The endpoints are core/views/reader_questions.py; every one needs the
 * superuser's session, which authorizedFetch carries.
 *
 * No React here. The page's request hook is
 * components/admin/reader-questions/useAdminGet.ts.
 */

import { authorizedFetch } from "@/lib/api";

// ---------------------------------------------------------------- the page

export const PAGE_PATH = "/admin/socrates-questions";

export const TABS = ["questions", "interests", "gaps", "ideas"] as const;
export type Tab = (typeof TABS)[number];

/** The tab an address names; anything else is the first tab. */
export function tabFrom(raw: string | null | undefined): Tab {
  return (TABS as readonly string[]).includes(raw ?? "")
    ? (raw as Tab)
    : "questions";
}

/** A positive whole number from the address (`?need=12`), else null. */
export function idFrom(raw: string | null | undefined): number | null {
  if (!raw || !/^\d{1,9}$/.test(raw)) return null;
  const n = Number(raw);
  return n > 0 ? n : null;
}

/** The page's address for a tab. The Ideas tab can name the need to open. */
export function pageHref(tab: Tab, need?: number | null): string {
  const query = new URLSearchParams();
  if (tab !== "questions") query.set("tab", tab);
  if (tab === "ideas" && need) query.set("need", String(need));
  const qs = query.toString();
  return qs ? `${PAGE_PATH}?${qs}` : PAGE_PATH;
}

// ---------------------------------------------------------------- types

export type Origin = "typed" | "chip" | "next";

export type OutcomeTag =
  | "not_on_file"
  | "nothing_found"
  | "cut_off"
  | "slow"
  | "no_source"
  | "web"
  | "repeat"
  | "not_saved";

export type Served = "yes" | "partly" | "no";

export interface CompanyRef {
  id: number;
  name: string;
  slug: string | null;
  ticker: string | null;
}

export interface CompanyBrief extends CompanyRef {
  exchange: string | null;
}

/** A reader as the owner sees one: a number and a role, never a name. */
export interface ReaderRef {
  id: number;
  role: string;
  joined: string | null;
  /** "Reader 41 · investor, joined Nov 23" */
  label: string;
}

export interface NeedRef {
  id: number;
  phrase: string;
}

/** Reader Needs' reading of one question. */
export interface QuestionCase {
  want: string;
  intent: string;
  served: Served;
  reason: string;
  disputes_data: boolean;
  need: NeedRef | null;
}

export interface QuestionRow {
  /** null on a row that never became a turn (`not_saved`). */
  turn_id: number | null;
  dialogue_id: number | null;
  asked_at: string;
  question: string;
  mode: string;
  origin: Origin;
  position: number | null;
  first_question: boolean;
  came_back: boolean;
  reader: ReaderRef;
  companies: CompanyRef[];
  consent: boolean;
  is_public: boolean;
  /** OutcomeTag values; typed loosely so a tag added later still draws. */
  tags: string[];
  tools: string[];
  families: string[];
  /** Company names he could not find. */
  misses: string[];
  seconds: number | null;
  cited: number;
  answered: boolean;
  case: QuestionCase | null;
  /** Only on `not_saved` rows: "closed" = the reader left, else it failed. */
  outcome?: string;
}

/** The same words asked by two or more readers. */
export interface QuestionGroup {
  question: string;
  readers: number;
  times: number;
  origin: Origin;
  last_asked_at: string;
}

export interface QuestionList {
  total: number;
  page: number;
  page_size: number;
  readers: number;
  results: QuestionRow[];
  groups: QuestionGroup[];
}

export interface ToolLogEntry {
  tool?: string | null;
  seconds?: number | null;
  found?: boolean | null;
  error?: string | null;
}

export interface TranscriptTurn {
  id: number;
  role: "user" | "assistant";
  content: string;
  mode: string;
  /** Opaque: whatever the answer's Evidence panel stored. */
  sources: unknown[];
  follow_up: string | null;
  tools_called: string[];
  partial: boolean;
  created_at: string;
  negative: boolean;
  duration_ms: number | null;
  rounds: number | null;
  tool_log: ToolLogEntry[];
}

export interface Transcript {
  dialogue_id: number;
  turn_id: number;
  title: string;
  company: CompanyBrief | null;
  reader: ReaderRef;
  consent: boolean;
  is_public: boolean;
  publish_requested_at: string | null;
  publish_request_declined_at: string | null;
  asked_at: string;
  turns: TranscriptTurn[];
}

export interface InterestCompany extends CompanyRef {
  questions: number;
  typed: number;
  readers: number;
  watchers: number;
}

export interface Interests {
  days: number | null;
  questions: number;
  readers: number;
  reader_accounts: number;
  origin: Partial<Record<Origin, number>>;
  about_a_company: number;
  name_only: number;
  companies: InterestCompany[];
  topics: { topic: string; answers: number; share: number }[];
  metals: { metal: string; questions: number }[];
  /** Twelve weeks, oldest first; `week` is its Monday (YYYY-MM-DD). */
  weeks: { week: string; questions: number; readers: number; typed: number }[];
  roles: { role: string; readers: number; questions: number }[];
  came_back: number;
  groups: QuestionGroup[];
}

export type RequestStatus = "new" | "onboarded" | "alias" | "declined";

/** A company a reader asked for that no tool could resolve. */
export interface CompanyRequestRow {
  id: number;
  label: string;
  status: RequestStatus;
  spellings: string[];
  company: CompanyBrief | null;
  hint: CompanyBrief | null;
  /** ticker_suffix: the ticker without its exchange suffix; resolves_now:
   *  what Socrates' look-up finds for it today (never applied by itself);
   *  close_spelling: the closest name on file. */
  hint_kind: "" | "ticker_suffix" | "resolves_now" | "close_spelling";
  first_asked_at: string;
  last_asked_at: string;
  notified_at: string | null;
  decided_at: string | null;
  note: string;
  question: string;
  watchers: number;
  misses: number;
  readers: number;
  by_staff: number;
  /** On the answer to a merge: the request that was folded into this one
   *  and no longer exists. */
  merged_from?: number;
}

export interface Gaps {
  days: number | null;
  questions: number;
  tags: Record<string, number>;
  dead_ends: QuestionRow[];
  one_question_dialogues: number;
  dialogues: number;
  requests: CompanyRequestRow[];
  requests_open: number;
}

export type RequestAction =
  "alias" | "onboarded" | "decline" | "reopen" | "merge";

/** What a decision on a company request sends. */
export interface RequestDecision {
  action: RequestAction;
  company_id?: number;
  /** "merge": the request this one is the same company as. */
  into_id?: number;
  note?: string;
}

export type Effort = "S" | "M" | "L";
export type BacklogState = "" | "planned" | "done";
export type NeedStatus = "open" | "declined";

export interface Proposal {
  id: number;
  week: string;
  need: NeedRef;
  title: string;
  what_exists: string;
  smallest_change: string;
  effort: Effort;
  case_ids: number[];
  questions: number;
  readers: number;
  backlog_line: string;
  on_backlog: string;
  backlog: BacklogState;
  /** "" when the need behind it is no longer on file. */
  status: NeedStatus | "";
}

export interface NeedTally {
  asked: number;
  served: number;
}

export interface NeedExample {
  id: number;
  turn_id: number | null;
  reader_id: number;
  origin: Origin;
  question: string;
  want: string;
  served: Served;
  reason: string;
  asked_at: string;
}

export interface Need {
  id: number;
  phrase: string;
  kind: string;
  status: NeedStatus;
  backlog: BacklogState;
  tag: string;
  note: string;
  shipped_at: string | null;
  score: null | { shipped_at: string; before: NeedTally; since: NeedTally };
  stats: {
    questions: number;
    readers: number;
    unserved: number;
    unserved_readers: number;
    typed_unserved_readers: number;
    served: number;
    weight: number;
    reasons: Record<string, number>;
    last_asked_at: string | null;
  };
  examples: NeedExample[];
}

export interface NeedsBoard {
  week: string | null;
  cost_30_days_usd: number;
  model: string;
  min_readers: number;
  max_proposals: number;
  proposals: Proposal[];
  needs: Need[];
}

// ---------------------------------------------------------------- addresses

/** The Questions tab's filters. `days` is a number of days or "all". */
export interface QuestionFilters {
  days: string;
  origin: "" | Origin;
  tag: "" | OutcomeTag;
  /** The words box, already trimmed and debounced. */
  q: string;
  reader: { id: number; label: string } | null;
  company: { id: number; name: string } | null;
  page: number;
}

export const DEFAULT_FILTERS: QuestionFilters = {
  days: "30",
  origin: "",
  tag: "",
  q: "",
  reader: null,
  company: null,
  page: 1,
};

export function questionsPath(f: QuestionFilters): string {
  const query = new URLSearchParams({ days: f.days });
  if (f.origin) query.set("origin", f.origin);
  if (f.tag) query.set("tag", f.tag);
  if (f.company) query.set("company", String(f.company.id));
  if (f.reader) query.set("reader", String(f.reader.id));
  if (f.q) query.set("q", f.q);
  if (f.page > 1) query.set("page", String(f.page));
  return `/admin/reader-questions/?${query.toString()}`;
}

export const transcriptPath = (turnId: number) =>
  `/admin/reader-questions/${turnId}/`;

export const interestsPath = (days: string) =>
  `/admin/reader-questions/interests/?days=${encodeURIComponent(days)}`;

export const gapsPath = (days: string) =>
  `/admin/reader-questions/gaps/?days=${encodeURIComponent(days)}`;

export const NEEDS_PATH = "/admin/reader-needs/";

// ---------------------------------------------------------------- requests

/** A line of text under `key` in a JSON body, or "". */
function line(data: unknown, key: string): string {
  if (!data || typeof data !== "object") return "";
  const value = (data as Record<string, unknown>)[key];
  return typeof value === "string" ? value : "";
}

/** The body of an answer, or an Error carrying the endpoint's own `error`
 *  line (a 400's reason; `detail` is DRF's word on a 401 or 403) or the
 *  status ("HTTP 500": before migration 0173 a tab's endpoint can answer
 *  that). */
async function answer<T>(res: Response): Promise<T> {
  const data: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(
      line(data, "error") || line(data, "detail") || `HTTP ${res.status}`,
    );
  }
  if (data === null) throw new Error("The server's answer could not be read");
  return data as T;
}

export function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return authorizedFetch(path, { signal }).then((res) => answer<T>(res));
}

export function postJson<T>(path: string, body: object): Promise<T> {
  return authorizedFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then((res) => answer<T>(res));
}

/** Ask the reader to offer their dialogue for publication (`ask: true`), or
 *  take the request back. Answers with the dialogue again. */
export const askToPublish = (dialogueId: number, ask: boolean) =>
  postJson<Transcript>(
    `/admin/reader-questions/dialogue/${dialogueId}/ask-publish/`,
    { ask },
  );

export const decideCompanyRequest = (id: number, body: RequestDecision) =>
  postJson<CompanyRequestRow>(`/admin/company-requests/${id}/`, body);

/** Decline or reopen a need. Answers with the whole board again. */
export const decideNeed = (
  id: number,
  body: { action: "decline" | "reopen"; note?: string },
) => postJson<NeedsBoard>(`/admin/reader-needs/${id}/`, body);

// ---------------------------------------------------------------- words

/** "Ask it myself": Ask Socrates with the question typed in, never sent. */
export const askHref = (question: string) =>
  `/ask-socrates?q=${encodeURIComponent(question)}`;

export const ASK_TITLE =
  "Opens Ask Socrates with this question typed in. Nothing is sent until you send it.";

/** "last 30 days" / "all time" for a window (`null` is the API's "all"). */
export const windowWords = (days: string | number | null): string =>
  days === null || days === "all" || days === "0"
    ? "all time"
    : `last ${days} days`;

export const ORIGIN_OPTIONS: { value: "" | Origin; label: string }[] = [
  { value: "", label: "All" },
  { value: "typed", label: "Typed" },
  { value: "chip", label: "Chip" },
  { value: "next", label: "Socrates' follow-up" },
];

/** The small tag on a row that was not typed. */
export const ORIGIN_TAG: Record<Origin, string> = {
  typed: "typed",
  chip: "chip",
  next: "his follow-up",
};

/** The outcome filter's choices, and the Gaps tab's tiles. */
export const TAG_TITLES: Record<OutcomeTag, string> = {
  not_on_file: "Not on file",
  nothing_found: "Nothing found",
  cut_off: "Cut off",
  slow: "Slow",
  no_source: "No source",
  web: "Went to the web",
  repeat: "Asked twice",
  not_saved: "Not saved",
};

export const OUTCOME_TAGS = Object.keys(TAG_TITLES) as OutcomeTag[];

/** Codes as words: "answer_fell_short" -> "answer fell short". */
export const spaced = (code: string) => code.replace(/_/g, " ").trim();

/** The words on a row's outcome chip. */
export function tagWords(
  tag: string,
  row: Pick<QuestionRow, "misses" | "seconds" | "outcome">,
): string {
  switch (tag) {
    case "not_on_file":
      return row.misses.length
        ? `not on file: ${row.misses.join(", ")}`
        : "not on file";
    case "nothing_found":
      return "nothing found";
    case "cut_off":
      return "cut off";
    case "slow":
      return row.seconds ? `slow (${row.seconds} s)` : "slow";
    case "no_source":
      return "no source";
    case "web":
      return "web";
    case "repeat":
      return "asked twice";
    case "not_saved":
      return row.outcome === "closed"
        ? "not saved (reader left)"
        : "not saved (failed)";
    default:
      return spaced(tag);
  }
}

/** Tags that say the reader was let down; the rest are drawn neutral. */
const AMBER_TAGS = new Set([
  "not_on_file",
  "nothing_found",
  "cut_off",
  "repeat",
  "not_saved",
]);
export const tagIsAmber = (tag: string) => AMBER_TAGS.has(tag);

export const SERVED_WORDS: Record<Served, string> = {
  yes: "got it",
  partly: "partly",
  no: "did not get it",
};

/** Why a question was not served, as words; "" when there is none to say. */
export function reasonWords(served: Served, reason: string): string {
  if (served === "yes" || !reason || reason === "none") return "";
  return spaced(reason);
}

export const EFFORT_WORDS: Record<Effort, string> = {
  S: "Small",
  M: "Medium",
  L: "Large",
};

/** Sources that cite something, by the rule the list's `cited` uses
 *  (core/reader_questions.py NOT_CITED): not the "checked" trail, not the
 *  Watch button. */
export function citedCount(sources: unknown[]): number {
  return sources.filter((s) => {
    if (!s || typeof s !== "object") return false;
    const kind = (s as { kind?: unknown }).kind;
    return kind !== "checked" && kind !== "action";
  }).length;
}

// ---------------------------------------------------------------- dates

/** "Nov 23, 2026, 3:12 PM" on Toronto's clock, the platform's; "" when
 *  missing or unparseable. */
export function whenToronto(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/Toronto",
  });
}

/** "Nov 23" for a week's Monday given as YYYY-MM-DD. */
export function weekLabel(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return day;
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}
