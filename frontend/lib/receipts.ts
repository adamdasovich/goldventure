/**
 * Show me the receipts: the numbered markers in a Socrates answer and what
 * each one points at (backend claude_integration/receipts.py, 2026-12-04).
 *
 * The server sends, with an answer, a list of receipts: where each marker
 * stands in the answer's text (`at`, a character offset in the text exactly
 * as it was streamed) and one reference per source cited. The answer's text
 * itself carries no markers, so everything that reads it elsewhere (the
 * Saturday email, a published page's excerpt, the history sent back to the
 * model) is untouched. Here the markers are set into the text as private-use
 * characters just before it is drawn, and the renderer turns each into a
 * button.
 *
 * Imports nothing: tests/unit/receipts.test.mjs loads it from a data: URL.
 */

export interface ReceiptRef {
  /** passage: the cited paragraphs, shown. document: the document was
   *  cited and the claim's figures are not in the paragraphs pointed at.
   *  record: a row of the platform's own tables. computed: a tool worked
   *  the figure out. */
  kind: "passage" | "document" | "record" | "computed";
  /** "From this document", "From the record", "Computed"; empty for a
   *  passage. Written by the server. */
  label?: string;
  title?: string;
  date?: string;
  page?: number | null;
  section?: string;
  url?: string;
  tool?: string;
  /** The cited text, and a little of the passage on either side. */
  quote?: string;
  before?: string;
  after?: string;
  /** The claim's figures found in the cited text. */
  matched?: string[];
  open_url?: string;
  open_label?: string;
}

export interface SocratesReceipt {
  n: number;
  start: number;
  at: number;
  refs: ReceiptRef[];
}

/** The feature's name, on the sheet and the panel (the doc's pick). */
export const RECEIPTS_LABEL = "Show me the receipts";

const OPEN = "";
const CLOSE = "";
const MARK_RE = /(\d+)/g;
const LINK_OR_CODE_RE = /\[[^\]\n]+\]\([^)\s]+\)|`[^`\n]+`/g;
const TABLE_ROW_RE = /^\s*\|.*\|\s*$/;

/** Where a marker asked for at `at` can stand without breaking the
 *  markdown around it: after a link or a code span it fell inside, inside
 *  the last cell of a table row it would otherwise follow (a row has to end
 *  on its pipe), and outside a pair of asterisks it would split. */
export function safePlace(text: string, at: number): number {
  let place = Math.max(0, Math.min(at, text.length));
  LINK_OR_CODE_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = LINK_OR_CODE_RE.exec(text)) !== null) {
    if (m.index >= place) break;
    if (place < m.index + m[0].length) {
      place = m.index + m[0].length;
      break;
    }
  }
  while (
    place > 0 &&
    place < text.length &&
    text[place - 1] === "*" &&
    text[place] === "*"
  ) {
    place += 1;
  }
  const lineStart = text.lastIndexOf("\n", place - 1) + 1;
  const nextBreak = text.indexOf("\n", place);
  const lineEnd = nextBreak === -1 ? text.length : nextBreak;
  const line = text.slice(lineStart, lineEnd);
  if (TABLE_ROW_RE.test(line)) {
    const lastPipe = lineStart + line.lastIndexOf("|");
    const firstPipe = lineStart + line.indexOf("|");
    if (place > lastPipe) {
      place = lastPipe;
      while (place > firstPipe + 1 && text[place - 1] === " ") place -= 1;
    } else if (place <= firstPipe) {
      place = firstPipe + 1;
    }
  }
  return place;
}

/** `text` with a marker set in for every receipt, lowest number first where
 *  two share a place. A receipt whose offset is outside the text (an answer
 *  cut short, an edited one) is left out. */
export function withMarkers(
  text: string,
  receipts: SocratesReceipt[] | undefined | null,
): string {
  if (!text || !receipts || receipts.length === 0) return text;
  const placed = receipts
    .filter(
      (r) =>
        r &&
        Number.isInteger(r.n) &&
        Number.isInteger(r.at) &&
        r.at > 0 &&
        r.at <= text.length &&
        Array.isArray(r.refs) &&
        r.refs.length > 0,
    )
    .map((r) => ({ n: r.n, place: safePlace(text, r.at) }))
    .sort((a, b) => b.place - a.place || b.n - a.n);
  let out = text;
  for (const { n, place } of placed) {
    out = `${out.slice(0, place)}${OPEN}${n}${CLOSE}${out.slice(place)}`;
  }
  return out;
}

/** A piece of marked text as its parts: strings, and marker numbers. */
export function splitMarkers(text: string): Array<string | number> {
  const parts: Array<string | number> = [];
  let last = 0;
  MARK_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = MARK_RE.exec(text)) !== null) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    parts.push(Number(m[1]));
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

export function hasMarkers(text: string): boolean {
  return text.includes(OPEN);
}

/** The text with its markers taken out (a link's label, a code span). */
export function stripMarkers(text: string): string {
  return text.includes(OPEN) ? text.replace(MARK_RE, "") : text;
}

/** The markers a piece of text holds, in order. */
export function markersIn(text: string): number[] {
  return splitMarkers(text).filter((p): p is number => typeof p === "number");
}

/** "November 25, 2026 · page 41 · Mineral Resources": what the server gave
 *  of date, page and section, in that order. */
export function refDetails(ref: ReceiptRef): string {
  const parts: string[] = [];
  if (ref.date) {
    const d = /^\d{4}-\d{2}-\d{2}/.test(ref.date)
      ? new Date(`${ref.date.slice(0, 10)}T12:00:00Z`)
      : null;
    parts.push(
      d && !Number.isNaN(d.getTime())
        ? d.toLocaleDateString("en-CA", {
            year: "numeric",
            month: "long",
            day: "numeric",
            timeZone: "UTC",
          })
        : ref.date,
    );
  }
  if (ref.page) parts.push(`page ${ref.page}`);
  if (ref.section) parts.push(ref.section);
  return parts.join(" · ");
}
