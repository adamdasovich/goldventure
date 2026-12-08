/**
 * The text a reader types into the question box, as the company look-up
 * reads it (hooks/useCompanyMatch.ts, GET socrates/company-match/;
 * 2026-12-08). Imports nothing but types, so tests/unit/companyMatch.test.mjs
 * can load it.
 */
import type { SocratesCompanyMatch } from "@/lib/api";

/** The server answers nothing past these: the text is a question then. */
export const MATCH_MAX_WORDS = 6;
export const MATCH_MAX_CHARS = 80;

/** The text as it is looked up: trimmed, runs of whitespace as one space;
 *  "" when it cannot name a company (a "?", the @ picker, too long, under
 *  two characters). */
export function matchQuery(text: string): string {
  const q = text.trim().replace(/\s+/g, " ");
  if (
    q.length < 2 ||
    q.length > MATCH_MAX_CHARS ||
    q.includes("?") ||
    q.startsWith("@") ||
    q.split(" ").length > MATCH_MAX_WORDS
  )
    return "";
  return q;
}

/** What the server said, kept only when there is something to show: the
 *  companies it names, or "not covered" (with the closest name, if any). */
export function usableMatch(
  r: SocratesCompanyMatch | undefined | null,
): SocratesCompanyMatch | null {
  if (!r || typeof r !== "object") return null;
  const matches = Array.isArray(r.matches)
    ? r.matches.filter(
        (m) =>
          m && typeof m.id === "number" && typeof m.name === "string" && m.name,
      )
    : [];
  const closest =
    r.closest && typeof r.closest.id === "number" && r.closest.name
      ? r.closest
      : null;
  if (matches.length) return { matches, not_covered: false, closest: null };
  if (r.not_covered === true)
    return { matches: [], not_covered: true, closest };
  return null;
}
