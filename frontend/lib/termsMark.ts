/**
 * The Unimpressed mark (backend core/terms_mark.py, 2026-12-05; the
 * personality layer doc, section 1): a grey mark on ONE financing's terms
 * when two or more published triggers hold for the same round. Every word
 * comes from the server; this file only types it.
 */

export interface TermsMarkLink {
  label: string;
  url: string;
}

export interface TermsMarkTrigger {
  key: "discount" | "warrant" | "raises" | "count" | string;
  /** The short fact, as in the doc's tooltip ("Third raise in 12 months."). */
  text: string;
  /** The figures behind it. */
  detail: string;
  links?: TermsMarkLink[];
}

export interface TermsMark {
  version: number;
  label: string;
  /** "Company: Private placement, announced ..., closed ..." */
  round: string;
  triggers: TermsMarkTrigger[];
  release: { url: string | null; date: string; text: string };
  /** The label, the facts that fired and the release, for a hover title. */
  tooltip: string;
  aria: string;
  /** The published method: an opening line, then one line a rule. */
  method: string[];
}
