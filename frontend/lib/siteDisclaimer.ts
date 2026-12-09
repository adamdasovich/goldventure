/**
 * The site-wide line (SEO plan, 2026-12-09): under every page by
 * components/SiteDisclaimer.tsx, on /about and on /terms. Profiles and
 * tool pages carried no "information, not investment advice" line. One
 * string so the three cannot drift.
 */
export const SITE_DISCLAIMER =
  "Information only, not investment advice. Data is extracted from company disclosure and may contain errors; check the source.";

/** The full-height chat page, which states "Socrates cites. He does not
 *  recommend." under every answer (its published answers, /ask-socrates/q/,
 *  keep the line), and pages with no page furniture. */
export const NO_DISCLAIMER_EXACT = ["/ask-socrates"];
export const NO_DISCLAIMER_PREFIXES = ["/admin", "/embed"];

export function showsDisclaimer(pathname: string | null): boolean {
  if (!pathname) return true;
  if (NO_DISCLAIMER_EXACT.includes(pathname)) return false;
  return !NO_DISCLAIMER_PREFIXES.some(
    (p) => pathname === p || pathname.startsWith(`${p}/`),
  );
}
