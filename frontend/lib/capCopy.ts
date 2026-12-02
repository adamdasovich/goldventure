/**
 * The reader at the daily cap: what the count means, what the panel says,
 * and which question is kept for them (item 10 of the engagement plan,
 * 2026-11-27).
 *
 * Measured on production that day: 10 readers had used all three questions
 * in a day, 7 of them on the day they signed up and in a median of 8
 * minutes, and 2 of the 10 asked again on a later day. On 3 of the last 7
 * cap days the reader sent a fourth question from a page that had forgotten
 * the count and got a red error with "Try again in a moment". The strip
 * under the third answer said "He returns after midnight"; one reader read
 * it at 00:37 Toronto time and came back at 06:34.
 *
 * So the panel says when in the reader's own time, counts down to it, and
 * keeps the question they could not ask.
 *
 * Imports nothing: tests/unit/capCopy.test.mjs loads it by itself.
 */

/** Today's count, as the server gave it. */
export interface Quota {
  messagesToday: number;
  /** 0 = no daily limit (a paid plan, a superuser). */
  messageLimit: number;
  /** When the count turns over, on THIS device's clock (ms since the
   *  epoch): what the countdown and the unlock go by. null from a server
   *  that did not say. */
  resetsAt: number | null;
  /** The same moment as the server names it (Toronto's coming midnight),
   *  for saying what time that is where the reader is. */
  resetsClock?: number | null;
}

/** The `usage_remaining` object of a chat answer, a refusal, or
 *  socrates/usage/. */
export interface ServerUsage {
  messages_today: number;
  message_limit: number;
  resets_at?: string | null;
  /** Seconds until then by the server's clock. */
  resets_in?: number | null;
}

/**
 * `now` is this device's clock when the count arrived. The reset is placed
 * on that clock from the server's "seconds from now", not read from the
 * server's timestamp: on a device whose clock is set ahead, a timestamp
 * already "past" would read as "the day has turned", the box would open,
 * and every question would go to the server to be refused.
 */
export function quotaFromServer(
  usage: ServerUsage | null | undefined,
  now: number,
): Quota | null {
  if (
    !usage ||
    typeof usage.messages_today !== "number" ||
    typeof usage.message_limit !== "number"
  ) {
    return null;
  }
  const at = usage.resets_at ? Date.parse(usage.resets_at) : NaN;
  const clock = Number.isFinite(at) ? at : null;
  const inSeconds =
    typeof usage.resets_in === "number" && usage.resets_in > 0
      ? usage.resets_in
      : null;
  return {
    messagesToday: usage.messages_today,
    messageLimit: usage.message_limit,
    resetsAt: inSeconds != null ? now + inSeconds * 1000 : clock,
    resetsClock: clock,
  };
}

/**
 * True while the reader has no question left today. Past `resetsAt` the
 * count is yesterday's, so a tab left open overnight unlocks by itself
 * (until 2026-11-27 its box stayed disabled until the page was reloaded).
 */
export function atCap(quota: Quota | null | undefined, now: number): boolean {
  if (!quota || quota.messageLimit <= 0) return false;
  if (quota.messagesToday < quota.messageLimit) return false;
  return quota.resetsAt == null || now < quota.resetsAt;
}

/** Questions left today; null when there is no daily limit or no count. */
export function questionsLeft(
  quota: Quota | null | undefined,
  now: number,
): number | null {
  if (!quota || quota.messageLimit <= 0) return null;
  if (quota.resetsAt != null && now >= quota.resetsAt) {
    return quota.messageLimit;
  }
  return Math.max(0, quota.messageLimit - quota.messagesToday);
}

const WORDS = [
  "zero",
  "one",
  "two",
  "three",
  "four",
  "five",
  "six",
  "seven",
  "eight",
  "nine",
  "ten",
];

function word(n: number): string {
  return Number.isInteger(n) && n >= 0 && n <= 10 ? WORDS[n] : String(n);
}

function capitalised(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** "That is your three for today." */
export function capHeadline(limit: number): string {
  if (limit === 1) return "That is your question for today.";
  return `That is your ${word(limit)} for today.`;
}

/** "in 4 h 20 min", rounded up to the minute so it never says zero. */
export function countdown(msLeft: number): string {
  const minutes = Math.max(1, Math.ceil(msLeft / 60_000));
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h === 0) return `in ${m} min`;
  if (m === 0) return `in ${h} h`;
  return `in ${h} h ${m} min`;
}

/**
 * When the questions are back. `localClock` is that instant on the reader's
 * own clock ("9:00 PM") when it is not midnight there, i.e. when they are
 * not on Toronto's time; null when they are, and the line says "midnight"
 * alone.
 */
export function resetLine(
  limit: number,
  resetsAt: number | null,
  now: number,
  localClock: string | null,
): string {
  const more = `${capitalised(word(limit))} more`;
  if (resetsAt == null || resetsAt <= now) {
    return `${more} after midnight, Toronto time.`;
  }
  const left = countdown(resetsAt - now);
  if (localClock) {
    return `${more} at midnight Toronto time: ${localClock} where you are, ${left}.`;
  }
  return `${more} at midnight, ${left}.`;
}

// ---------------------------------------------------------------- kept question

/**
 * The question a reader at the cap could not ask, kept for when the count
 * is back: the one they typed (or picked) with none left, else the "Next"
 * question Socrates proposed under their last answer, which the page used
 * to withhold at the cap. `dialogueId` is the conversation it belongs to: a
 * follow-up ("Who was the lead agent on it?") means nothing outside it.
 */
export interface KeptQuestion {
  question: string;
  source: "typed" | "next";
  dialogueId?: number | null;
  companyId?: number | null;
  companyName?: string | null;
  /** The account it was kept for; another account in the same browser
   *  never sees it. */
  userId?: number | null;
  savedAt: number;
}

/** Kept this long: over a weekend, not forever. */
export const KEPT_TTL_MS = 3 * 24 * 60 * 60 * 1000;

export function keptIsLive(
  kept: KeptQuestion | null | undefined,
  now: number,
  userId: number | null | undefined,
): kept is KeptQuestion {
  if (!kept || typeof kept.question !== "string" || !kept.question.trim()) {
    return false;
  }
  if (typeof kept.savedAt !== "number" || now - kept.savedAt > KEPT_TTL_MS) {
    return false;
  }
  return kept.userId == null || userId == null || kept.userId === userId;
}

/**
 * Whether `incoming` takes the place of what is kept. The reader's own
 * words always do. Socrates' proposal never replaces the reader's: it only
 * fills an empty place or follows an earlier proposal.
 */
export function replacesKept(
  current: KeptQuestion | null | undefined,
  incoming: KeptQuestion,
): boolean {
  if (!incoming.question.trim()) return false;
  if (!current) return true;
  return incoming.source === "typed" || current.source === "next";
}

// ---------------------------------------------------------------- the reminder

const WEEKDAYS = [
  "Sunday",
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
];

/**
 * What the panel says once the reminder is asked for: "One email on
 * Saturday morning, at 7:30 Toronto time." `dueDate` is the server's
 * YYYY-MM-DD, already Toronto's day, so its weekday is read as a plain date.
 */
export function reminderLine(dueDate: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dueDate || "");
  if (!m) return "One email when your questions are back.";
  const day = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])).getUTCDay();
  return `One email on ${WEEKDAYS[day]} morning, at 7:30 Toronto time.`;
}

// ---------------------------------------------------------------- watch

/** The parts of an answer's source row this reads. */
export interface SourceLike {
  kind: string;
  title: string;
  url?: string | null;
  action?: string;
  company_id?: number;
}

/**
 * The one company an answer is about, for "Watch {company}" under it: the
 * conversation's own company when it has one, else the company of the
 * answer's Watch row (a dossier), else the single company its rows link.
 * null when the answer is about several, or none: a Watch button has to
 * name what it watches.
 */
export function companyOfAnswer(
  sources: SourceLike[] | null | undefined,
  scope?: { companyId: number; companyName: string } | null,
): { id: number; name: string } | null {
  if (scope?.companyId) {
    return { id: scope.companyId, name: scope.companyName };
  }
  const rows = sources ?? [];
  const watch = new Map<number, string>();
  const linked = new Map<number, string>();
  for (const s of rows) {
    if (s.kind === "action" && s.action === "watch" && s.company_id) {
      watch.set(s.company_id, s.title);
    } else if (s.kind === "company" && s.url) {
      const m = /^\/companies\/(\d+)(?:[-/?#]|$)/.exec(s.url);
      // A person's row links their company under "Name, Title": the link
      // tells which company, the title is not its name.
      if (m) {
        const id = Number(m[1]);
        const named = !s.title.includes(", ");
        if (named || !linked.has(id)) linked.set(id, named ? s.title : "");
      }
    }
  }
  const pick = watch.size ? watch : linked;
  if (pick.size !== 1) return null;
  const [[id, name]] = [...pick.entries()];
  return name ? { id, name } : null;
}

/** The most companies "Watch these N" offers under one answer. */
export const WATCH_MANY_MAX = 8;

/**
 * The companies an answer about several links by name (a screen, a list of
 * financings, peer valuations), in the order it links them, for "Watch
 * these N" under it (2026-12-02). A person's row ("Name, Title") links a
 * company without naming it and is left out. Empty under two companies,
 * where companyOfAnswer's single Watch applies, and past WATCH_MANY_MAX the
 * first WATCH_MANY_MAX are offered.
 */
export function companiesOfAnswer(
  sources: SourceLike[] | null | undefined,
): { id: number; name: string }[] {
  const seen = new Map<number, string>();
  for (const s of sources ?? []) {
    if (s.kind !== "company" || !s.url || s.title.includes(", ")) continue;
    const m = /^\/companies\/(\d+)(?:[-/?#]|$)/.exec(s.url);
    if (!m) continue;
    const id = Number(m[1]);
    if (!seen.has(id)) seen.set(id, s.title);
  }
  if (seen.size < 2) return [];
  return [...seen.entries()]
    .slice(0, WATCH_MANY_MAX)
    .map(([id, name]) => ({ id, name }));
}
