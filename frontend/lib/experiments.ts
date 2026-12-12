/**
 * The site's A/B tests (A/B testing roadmap of 2026-12-11; the owner's
 * "go for it" the same evening, with the hero as B′). One cookie per test,
 * `jmi_ab_<id>`, value "a" or "b", 90 days.
 *
 * The rules every surface follows, here so the proxy and the browser read
 * the same ones:
 *
 * - A test assigns new visitors only from its `start` to the day before its
 *   `end` (Toronto days). From `end` on, nobody sees B and a cookie is
 *   ignored: a test left running past its cap ends by itself, as Control.
 * - A cookie already set is honoured before `start` too, so a variant can
 *   be looked at on production before it runs (set the cookie by hand).
 *   Events are sent only while the test runs, so such a look counts nowhere.
 * - The arm is never chosen from the user agent (Google's rule for tests:
 *   no cloaking). A visitor with a GA4 client id (`_ga`) gets the arm its
 *   hash gives, so two requests made before the cookie lands (a page and a
 *   prefetch) agree; one without gets a random arm.
 * - Events go to GA4 with the test and the arm in the event name
 *   (`ab_exposure_prof1_b`), which GA4 reports with no custom dimension to
 *   register; `manage.py ab_readout` reads them, and the sign-ups from the
 *   account (`User.ab_arms`, copied from these cookies at registration).
 *
 * Imports nothing: proxy.ts and the unit test load it as it is.
 */

export type Arm = "a" | "b";
export type ExperimentId = "prof1" | "guide1" | "home1";

export type Experiment = {
  /** What B changes, in words for the readout and the docs. */
  surface: string;
  /** First Toronto day a new visitor is assigned (inclusive). */
  start: string;
  /** First Toronto day nobody sees B (the 6-week cap; exclusive). */
  end: string;
};

export const EXPERIMENTS: Record<ExperimentId, Experiment> = {
  prof1: {
    surface: "Company profile: four-card catalyst strip above the tabs",
    start: "2026-12-21",
    end: "2027-02-01",
  },
  guide1: {
    surface:
      "Guides (NI 43-101, LIFE, flow-through): the record's three newest rows, each with an Ask, in the Socrates block",
    start: "2026-12-21",
    end: "2027-02-01",
  },
  home1: {
    surface:
      "Homepage hero (B′): a signed-out visitor's dropdown pick opens the published answer to that question",
    start: "2026-12-21",
    end: "2027-02-01",
  },
};

export const EXPERIMENT_IDS = Object.keys(EXPERIMENTS) as ExperimentId[];

export const COOKIE_PREFIX = "jmi_ab_";
export const COOKIE_MAX_AGE = 90 * 24 * 60 * 60;

/** The internal route the proxy rewrites a profile's arm B to:
 *  /companies/<id>-<slug>/ab-b. Never a public address: the proxy answers a
 *  direct request for it with a 404. */
export const PROFILE_B_SEGMENT = "ab-b";

export function cookieName(id: ExperimentId): string {
  return `${COOKIE_PREFIX}${id}`;
}

/** "2026-12-21" for an instant, on Toronto's calendar. */
export function torontoDay(now: Date): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Toronto",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

export type Phase = "before" | "running" | "ended";

export function phase(id: ExperimentId, now: Date): Phase {
  const day = torontoDay(now);
  const t = EXPERIMENTS[id];
  if (day >= t.end) return "ended";
  if (day < t.start) return "before";
  return "running";
}

export function parseArm(value: string | null | undefined): Arm | null {
  return value === "a" || value === "b" ? value : null;
}

/** The arm a seed gives for a test: FNV-1a over "<id>:<seed>", mixed. */
export function hashArm(id: ExperimentId, seed: string): Arm {
  let h = 0x811c9dc5;
  const s = `${id}:${seed}`;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  h ^= h >>> 16;
  h = Math.imul(h, 0x85ebca6b) >>> 0;
  h ^= h >>> 13;
  return (h & 1) === 1 ? "b" : "a";
}

export type ArmChoice = { arm: Arm; assign: boolean };

/**
 * The arm to serve, or null for "serve the page as it is, record nothing".
 * `assign` is true when the arm is new and the cookie should be set.
 */
export function chooseArm(
  id: ExperimentId,
  cookieValue: string | null | undefined,
  seed: string | null | undefined,
  now: Date,
  rand: () => number = Math.random,
): ArmChoice | null {
  const p = phase(id, now);
  if (p === "ended") return null;
  const kept = parseArm(cookieValue);
  if (kept) return { arm: kept, assign: false };
  if (p === "before") return null;
  const arm = seed ? hashArm(id, seed) : rand() < 0.5 ? "a" : "b";
  return { arm, assign: true };
}

/** A cookie's value from a `Cookie` header or `document.cookie`. */
export function readCookie(cookies: string, name: string): string | null {
  for (const part of cookies.split(";")) {
    const eq = part.indexOf("=");
    if (eq < 0) continue;
    if (part.slice(0, eq).trim() === name) {
      const raw = part.slice(eq + 1).trim();
      try {
        return decodeURIComponent(raw);
      } catch {
        return raw;
      }
    }
  }
  return null;
}

/** The `document.cookie` assignment that stores an arm. */
export function armCookie(id: ExperimentId, arm: Arm, secure: boolean): string {
  return (
    `${cookieName(id)}=${arm}; Path=/; Max-Age=${COOKIE_MAX_AGE}; SameSite=Lax` +
    (secure ? "; Secure" : "")
  );
}

/** GA4 event names: the test and the arm in the name, so GA4 reports them
 *  with nothing registered. Under GA4's 40 characters. */
export function exposureEvent(id: ExperimentId, arm: Arm): string {
  return `ab_exposure_${id}_${arm}`;
}

export function goalEvent(id: ExperimentId, arm: Arm): string {
  return `ab_goal_${id}_${arm}`;
}

/**
 * A guide's goal: a click that leaves the guide for the platform's own
 * research (a tool, a company, an index, the insider board, the financings,
 * Socrates). Glossary and other guides do not count: they are reading, not
 * research. A relative path or one on this site.
 */
const GUIDE_GOAL_PATHS = [
  "/investor-tools",
  "/companies/",
  "/ask-socrates",
  "/insiders",
  "/open-financings",
  "/closed-financings",
  "/financial-hub",
  "/indexes",
  "/reports/",
  "/data-exports",
  "/news",
  "/metals",
];

export function isGuideGoalHref(href: string | null | undefined): boolean {
  if (!href) return false;
  let path = href;
  const site = /^https?:\/\/(www\.)?juniorminingintelligence\.com/i;
  if (/^https?:\/\//i.test(href)) {
    if (!site.test(href)) return false;
    path = href.replace(site, "") || "/";
  }
  if (!path.startsWith("/")) return false;
  return GUIDE_GOAL_PATHS.some(
    (p) =>
      path === p ||
      path.startsWith(p.endsWith("/") ? p : `${p}/`) ||
      path.startsWith(`${p}?`),
  );
}

/** A question's words for matching: case, spacing, curly quotes and the
 *  closing mark aside. */
export function questionKey(q: string): string {
  return q
    .toLowerCase()
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201c\u201d]/g, '"')
    .replace(/\s+/g, " ")
    .trim()
    .replace(/[\s?.!]+$/, "");
}

/**
 * The homepage hero's B′ (home1): for each dropdown question, the slug of
 * the newest published answer whose first question has the same words.
 * `rows` newest first, as `socrates/public/` lists them. The editor makes a
 * question answerable here by asking it word for word and publishing it.
 */
export function matchPublishedAnswers(
  questions: string[],
  rows: { slug: string; question?: string | null }[],
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const q of questions) {
    const key = questionKey(q);
    const hit = rows.find((r) => r.question && questionKey(r.question) === key);
    if (hit) out[q] = hit.slug;
  }
  return out;
}
