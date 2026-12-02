/**
 * Today's Socrates count for the signed-in reader, in one place for the
 * page load: the /ask-socrates page, the pop-up and a company's dock read
 * the same store, so they cannot disagree about whether a question is left.
 *
 * Until 2026-11-27 each surface kept its own flag and learned the count
 * only from an answer it had itself received. A reader who used their three
 * on the page and opened the pop-up, or reloaded, got an open box that read
 * "3 questions a day", and their next question came back as a red error
 * (lib/capCopy.ts has the numbers). A tab left open did the opposite: its
 * box stayed disabled past midnight until the page was reloaded.
 *
 * The count is asked for when a surface mounts with a session
 * (socrates/usage/), replaced by every answer and every refusal, and
 * dropped at `resetsAt`, the instant the server turns the day over, when
 * the store asks again. Also here, because every surface shows them: the
 * question kept for a reader at the cap (localStorage, so it is still
 * there tomorrow), the reminder they asked for, and whether their Saturday
 * email is on.
 */

import {
  SESSION_EVENT,
  socratesAPI,
  type SocratesReminderState,
} from "@/lib/api";
import {
  atCap,
  keptIsLive,
  quotaFromServer,
  replacesKept,
  type KeptQuestion,
  type Quota,
  type ServerUsage,
} from "@/lib/capCopy";

export interface ReminderState {
  /** The Toronto day the email goes out, YYYY-MM-DD. */
  dueDate: string;
}

export interface QuotaState {
  quota: Quota | null;
  /** No question left today, as of the store's last change. */
  capped: boolean;
  reminder: ReminderState | null;
  /** null until the server has said. */
  saturdayEmail: boolean | null;
  /** "Tell me when unlimited questions are available" was pressed. */
  unlimitedInterest: boolean;
  kept: KeptQuestion | null;
}

const KEPT_KEY = "jmi_socrates_kept";
const EMPTY: QuotaState = {
  quota: null,
  capped: false,
  reminder: null,
  saturdayEmail: null,
  unlimitedInterest: false,
  kept: null,
};

function readKept(): KeptQuestion | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(KEPT_KEY);
    if (!raw) return null;
    const kept = JSON.parse(raw) as KeptQuestion;
    // Whose it is gets checked where the session is known (useSocrates).
    return keptIsLive(kept, Date.now(), null) ? kept : null;
  } catch {
    return null;
  }
}

function writeKept(kept: KeptQuestion | null) {
  try {
    if (kept) window.localStorage.setItem(KEPT_KEY, JSON.stringify(kept));
    else window.localStorage.removeItem(KEPT_KEY);
  } catch {
    // No storage: the question is kept for this page load only.
  }
}

let state: QuotaState = { ...EMPTY, kept: readKept() };
const listeners = new Set<() => void>();
let request: Promise<void> | null = null;
/* Bumped by every count an answer or a refusal brings, so a socrates/usage/
   reply that was asked for before it cannot put an older count back. */
let usageVersion = 0;
let timer: ReturnType<typeof setTimeout> | null = null;
let wired = false;

function set(patch: Partial<QuotaState>) {
  const next = { ...state, ...patch };
  next.capped = atCap(next.quota, Date.now());
  state = next;
  armTimer();
  listeners.forEach((l) => l());
}

/** The day has turned over: the count is yesterday's whatever the server
 *  answers, so drop it now and ask for today's. */
function onReset() {
  const q = state.quota;
  // Not yet (the tab was only looked at): the timer still stands.
  if (!q || q.resetsAt == null || Date.now() < q.resetsAt) return;
  usageVersion += 1;
  set({ quota: { ...q, messagesToday: 0, resetsAt: null, resetsClock: null } });
  void loadQuota(true);
}

function armTimer() {
  if (typeof window === "undefined") return;
  if (timer) {
    clearTimeout(timer);
    timer = null;
  }
  const at = state.quota?.resetsAt;
  if (at == null) return;
  const wait = at - Date.now();
  if (wait <= 0) return;
  // A little past the instant, so the server's own day has turned.
  timer = setTimeout(onReset, Math.min(wait + 1500, 2 ** 31 - 1));
}

function wire() {
  if (wired || typeof window === "undefined") return;
  wired = true;
  // A sleeping laptop or a throttled background tab runs the timer late:
  // look again when the tab is looked at.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") onReset();
  });
  // Signed out: nothing here is the next visitor's. The kept question stays
  // in storage under its account's id.
  window.addEventListener(SESSION_EVENT, (e) => {
    if ((e as CustomEvent).detail === null) {
      request = null;
      usageVersion += 1;
      set({
        quota: null,
        reminder: null,
        saturdayEmail: null,
        unlimitedInterest: false,
      });
    }
  });
  // The question kept in another tab.
  window.addEventListener("storage", (e) => {
    if (e.key === KEPT_KEY) set({ kept: readKept() });
  });
}

export function subscribeQuota(listener: () => void): () => void {
  wire();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getQuotaState(): QuotaState {
  return state;
}

/** What the server renders with: nothing known. */
export function getServerQuotaState(): QuotaState {
  return EMPTY;
}

function reminderFrom(r: SocratesReminderState | null | undefined) {
  return r?.due_date ? { dueDate: r.due_date } : null;
}

/**
 * Today's count from the server, once a page load (`force` asks again).
 * Never rejects: when the call fails the surfaces behave as they did
 * before it existed, and the next mount asks again.
 */
export function loadQuota(force = false): Promise<void> {
  if (request && !force) return request;
  const asked = usageVersion;
  const mine: Promise<void> = socratesAPI
    .usage()
    .then((r) => {
      if (request !== mine) return;
      const patch: Partial<QuotaState> = {
        reminder: reminderFrom(r.reminder),
        saturdayEmail: r.saturday_email === true,
        unlimitedInterest: r.unlimited_interest === true,
      };
      if (usageVersion === asked) {
        patch.quota = quotaFromServer(r.usage_remaining, Date.now());
      }
      set(patch);
    })
    .catch(() => {
      if (request === mine) request = null;
    });
  request = mine;
  return mine;
}

/** The count an answer or a refusal carried. */
export function applyUsage(usage: ServerUsage | null | undefined) {
  const quota = quotaFromServer(usage, Date.now());
  if (!quota) return;
  usageVersion += 1;
  // An older server sends no reset time: keep the one already known.
  if (quota.resetsAt == null && state.quota?.resetsAt != null) {
    quota.resetsAt = state.quota.resetsAt;
    quota.resetsClock = state.quota.resetsClock;
  }
  set({ quota });
}

/**
 * Keep a question for when the count is back. Returns false when what is
 * already kept stays (Socrates' proposal never replaces the reader's own
 * words). A reminder already asked for is told the new question.
 */
export function keepQuestion(kept: Omit<KeptQuestion, "savedAt">): boolean {
  const incoming: KeptQuestion = {
    ...kept,
    question: kept.question.replace(/\s+/g, " ").trim().slice(0, 500),
    savedAt: Date.now(),
  };
  if (!replacesKept(state.kept, incoming)) return false;
  writeKept(incoming);
  set({ kept: incoming });
  if (state.reminder) {
    socratesAPI
      .requestReminder({
        question: incoming.question,
        dialogue_id: incoming.dialogueId ?? null,
        company_id: incoming.companyId ?? null,
      })
      .catch(() => {});
  }
  return true;
}

export function clearKept() {
  if (!state.kept) return;
  writeKept(null);
  set({ kept: null });
}

/**
 * "Email me when I can ask again." The kept question goes with it; with
 * nothing kept, the conversation the reader is in (`fallback`) is where the
 * email's link opens. Rejects when the server refuses.
 */
export async function requestReminder(fallback: {
  dialogueId?: number | null;
  companyId?: number | null;
}): Promise<ReminderState | null> {
  const kept = state.kept;
  const r = await socratesAPI.requestReminder({
    question: kept?.question ?? "",
    dialogue_id: kept
      ? (kept.dialogueId ?? null)
      : (fallback.dialogueId ?? null),
    company_id: kept ? (kept.companyId ?? null) : (fallback.companyId ?? null),
  });
  const reminder = reminderFrom(r.reminder);
  set({ reminder });
  return reminder;
}

export async function cancelReminder(): Promise<void> {
  await socratesAPI.cancelReminder();
  set({ reminder: null });
}

export function setSaturdayEmail(on: boolean) {
  set({ saturdayEmail: on });
}

/** "Tell me when unlimited questions are available": recorded once on the
 *  account (backend socrates/unlimited-interest/). Rejects on failure. */
export async function registerUnlimitedInterest(): Promise<void> {
  await socratesAPI.unlimitedInterest();
  set({ unlimitedInterest: true });
}
