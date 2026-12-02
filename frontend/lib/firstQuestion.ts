/**
 * The first question a new account is offered, on the page load that follows
 * its registration (components/socrates/FirstQuestionOffer.tsx opens the Ask
 * Socrates pop-up with it; one tap sends).
 *
 * Why: of the 35 accounts opened between 2026-11-03 and 2026-11-26, the 14
 * that asked Socrates anything all did so within ten minutes of signing up,
 * seven of them in the first minute; the other 21 never asked. A registration
 * that came with a question (lib/pendingAction.ts) has it sent after the
 * reload. One that did not saw the same page again, and nothing on it
 * mentioned Socrates.
 *
 * The question depends on the page the account landed on. Each fixed
 * question was asked on production the day this was written and came back in
 * 7 to 12 seconds from one or two tool calls, with no web search; a wording
 * change wants the same check (c:/tmp/decisions/socrates_item3_live_2026_11_26.py).
 *
 * Imports nothing, so tests/unit/firstQuestion.test.mjs can load it as it
 * loads lib/format.ts.
 */

const KEY = "jmi_new_account";
/** The reload after registering takes seconds; a mark older than this is a
 *  tab that was left, and its owner is no longer at the sign-up moment. */
const MAX_AGE_MS = 10 * 60 * 1000;

/** Called by register() when the registration carried no saved question or
 *  Watch. sessionStorage: it belongs to the tab that registered. */
export function markNewAccount(): void {
  try {
    sessionStorage.setItem(KEY, String(Date.now()));
  } catch {
    /* no offer: the page as it was before this existed */
  }
}

/** Whether this page load follows a registration made in this tab. Removes
 *  the mark, so the offer is made once: a reload or the next page shows
 *  nothing. */
export function takeNewAccountMark(): boolean {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return false;
    sessionStorage.removeItem(KEY);
    const at = Number(raw);
    return Number.isFinite(at) && Date.now() - at <= MAX_AGE_MS;
  } catch {
    return false;
  }
}

/** Fired on window when the pop-up that carried the first-question offer
 *  closes, asked or not (contexts/AssistantContext.tsx). The watchlist step
 *  follows it (components/socrates/WatchlistNudge.tsx, 2026-12-02). */
export const FIRST_OFFER_CLOSED_EVENT = "jmi:first-offer-closed";

/** /companies: the directory. A screen of it, which the page cannot do. */
export const FIRST_QUESTION_COMPANIES =
  "Which copper juniors in British Columbia have a market cap under C$50 million?";

/** Every page with no question of its own (the owner's choice, 2026-11-26,
 *  over the daily "Socrates asks today" question: this one is always live
 *  data and its answer could be read before any new member got it). */
export const FIRST_QUESTION_DEFAULT =
  "Which companies had the most net insider buying in the last 90 days?";

/** A company's page: sent under that company's scope. */
export function firstQuestionForCompany(name: string): string {
  return `Give me the dossier on ${name}: projects, resource, cash, financings, insider trades and latest news.`;
}

/** Where no pop-up opens. /ask-socrates is the question box itself; on the
 *  others the visitor signed up to do something a pop-up would sit on top of
 *  (choose a plan, pay, change a password) or is not a reader at all. */
const NO_OFFER_PREFIXES = [
  "/ask-socrates",
  "/pricing",
  "/store",
  "/account",
  "/admin",
  "/reset-password",
];

export type FirstQuestionPlace =
  | { kind: "none" }
  | { kind: "companies" }
  | { kind: "company"; companyId: number }
  | { kind: "tool"; slug: string }
  | { kind: "default" };

function under(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/** Which rule a landing page falls under. */
export function firstQuestionPlace(pathname: string): FirstQuestionPlace {
  const path = pathname.replace(/\/+$/, "") || "/";
  if (NO_OFFER_PREFIXES.some((p) => under(path, p))) return { kind: "none" };
  if (path === "/companies") return { kind: "companies" };
  // /companies/<id>[-slug][/tab]: the segment's leading integer is the id,
  // as lib/companyUrl.ts parseCompanyIdParam reads it. /companies/commodity/
  // gold and the like have none and take the default question.
  const company = /^\/companies\/(\d+)(?:[^/]*)(?:\/|$)/.exec(path);
  if (company) return { kind: "company", companyId: Number(company[1]) };
  const tool = /^\/investor-tools\/([a-z0-9-]+)$/.exec(path);
  if (tool) return { kind: "tool", slug: tool[1] };
  return { kind: "default" };
}

export interface FirstQuestionOffer {
  question: string;
  /** Sent under this company, as its dock would send it. */
  scope?: { companyId: number; companyName: string };
  /** The rule that chose it (GA4 `key` on the socrates_first_offer_* events). */
  kind: "companies" | "company" | "tool" | "default";
}

/**
 * The offer for a landing page, or null where none is made.
 *
 * `company` is the company the page is showing, when it has said so
 * (lib/pageCompany.ts); a company page that has not falls back to the
 * default question, since the dossier question needs the name. `toolQuestion`
 * is the tool page's own Socrates question for a slug
 * (app/investor-tools/tools.ts); an unknown slug takes the default too.
 */
export function firstQuestionFor(
  pathname: string,
  context: {
    company?: { id: number; name: string } | null;
    toolQuestion?: (slug: string) => string | null | undefined;
  } = {},
): FirstQuestionOffer | null {
  const place = firstQuestionPlace(pathname);
  if (place.kind === "none") return null;
  if (place.kind === "companies") {
    return { question: FIRST_QUESTION_COMPANIES, kind: "companies" };
  }
  if (place.kind === "company") {
    const c = context.company;
    if (c && c.id === place.companyId && c.name.trim()) {
      return {
        question: firstQuestionForCompany(c.name.trim()),
        scope: { companyId: c.id, companyName: c.name.trim() },
        kind: "company",
      };
    }
  }
  if (place.kind === "tool") {
    const q = context.toolQuestion?.(place.slug);
    if (q && q.trim()) return { question: q.trim(), kind: "tool" };
  }
  return { question: FIRST_QUESTION_DEFAULT, kind: "default" };
}
