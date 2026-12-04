/**
 * The Dilution Receipt (2026-12-04, the Socrates Personality Layer doc,
 * section 4): a company's closed rounds as a till receipt.
 *
 * `GET companies/<id>/dilution-receipt/` (backend core/dilution_receipt.py)
 * gives every figure and every word: the header, each line's texts, the
 * totals block, the notes, the lead sentence and the share text. The
 * picture (app/embed/receipt/<id>), its page
 * (/investor-tools/dilution-tracker/receipt/<id>) and a share only draw
 * them, so they cannot disagree.
 *
 * Two pictures from one address: the receipt itself, 1200 px wide and as
 * tall as its lines, and `?shape=wide`, the 1200 x 630 card a link shows
 * (the header and the totals; a network crops a tall picture to its
 * middle).
 *
 * Pure (no run-time import), so the image route, the page and
 * tests/unit/dilutionReceipt.test.mjs share it.
 */

export const RECEIPT_SITE = "https://juniorminingintelligence.com";

export interface ReceiptLine {
  kind: "round" | "consolidation" | "earlier";
  date: string;
  date_text: string;
  label: string;
  /** A round's label as printed (starred when sold in new shares). */
  label_text?: string;
  shares?: number | null;
  shares_text?: string;
  price?: number | null;
  price_text?: string;
  price_average?: boolean;
  restated?: boolean;
  new_shares?: boolean;
  /** False: printed with its reason and left out of every total. */
  counted?: boolean;
  /** A consolidation's "lines above restated", a left-out round's reason. */
  note?: string;
  excluded_text?: string;
  url?: string | null;
  financing_id?: number;
}

export interface ReceiptTotalsLine {
  label: string;
  value: string;
  note: string;
}

export interface Receipt {
  company: {
    id: number;
    name: string;
    ticker: string;
    listing: string;
    path: string;
  };
  /** Set in place of everything below when there is no receipt. */
  reason?: string;
  from: string;
  printed: string;
  header: {
    brand: string;
    title: string;
    company: string;
    listing: string;
    window: string;
    printed: string;
    columns: string[];
  };
  lines: ReceiptLine[];
  totals: {
    rounds_listed: number;
    rounds_counted: number;
    from_rounds: number;
    shares_out: number;
    pct_of_today: number;
    warrants: number;
    gross_raised: number;
  };
  totals_lines: ReceiptTotalsLine[];
  summary: string;
  caption: string;
  card_line: string;
  notes: string[];
  footer: string;
  disclaimer: string;
}

/** True when the API answered with a receipt to draw. */
export function hasReceipt(r: Receipt | null | undefined): r is Receipt {
  return Boolean(r && !r.reason && r.lines?.length && r.totals_lines?.length);
}

/* The tall picture's measurements, in its own 1200 px wide units. Every
   row has a fixed height, so the height is known before it is drawn. */
export const RECEIPT_W = 1200;
export const RECEIPT_WIDE_H = 630;
export const RECEIPT_ROWS = {
  padTop: 48,
  head: 250,
  rule: 26,
  columns: 40,
  line: 48,
  total: 52,
  note: 34,
  /** The closing line, the disclaimer and the address. */
  foot: 136,
  padBottom: 40,
} as const;

/** The height of the tall receipt: its header, one row per line, the
 *  totals, the notes and the foot, with a dashed rule between the blocks. */
export function receiptHeight(
  r: Pick<Receipt, "lines" | "totals_lines" | "notes">,
): number {
  const R = RECEIPT_ROWS;
  return (
    R.padTop +
    R.head +
    R.rule +
    R.columns +
    R.rule +
    r.lines.length * R.line +
    R.rule +
    r.totals_lines.length * R.total +
    R.rule +
    r.notes.length * R.note +
    R.foot +
    R.padBottom
  );
}

/** A name cut to fit its column, on a word where one is near. */
export function clipText(text: string, max: number): string {
  if (text.length <= max) return text;
  const cut = text.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return `${(space > max * 0.6 ? cut.slice(0, space) : cut).trimEnd()}…`;
}

/** The receipt's own page: the address a share carries. */
export function receiptPagePath(companyId: number): string {
  return `/investor-tools/dilution-tracker/receipt/${companyId}`;
}

export function receiptPageUrl(companyId: number): string {
  return `${RECEIPT_SITE}${receiptPagePath(companyId)}`;
}

/** The picture: the tall receipt, or the 1200 x 630 card with `wide`. */
export function receiptImagePath(
  companyId: number,
  opts: { wide?: boolean; printed?: string } = {},
): string {
  const query = [
    opts.wide ? "shape=wide" : "",
    opts.printed ? `d=${opts.printed}` : "",
  ]
    .filter(Boolean)
    .join("&");
  return `/embed/receipt/${companyId}${query ? `?${query}` : ""}`;
}

function attr(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

/** The HTML a site pastes to show the receipt: 1200 px wide, shown at half
 *  that, linked to its page on the full address. */
export function receiptSnippet(
  companyId: number,
  companyName: string,
  height: number,
): string {
  return (
    `<a href="${receiptPageUrl(companyId)}?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=receipt" target="_blank" rel="noopener">` +
    `<img src="${RECEIPT_SITE}/embed/receipt/${companyId}" ` +
    `alt="${attr(companyName)}: its financing rounds on file, itemised with the price paid" ` +
    `width="600" height="${Math.round(height / 2)}" style="max-width:100%;height:auto;border:0" loading="lazy">` +
    `</a>`
  );
}
