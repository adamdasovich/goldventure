/**
 * Formatting shared by the guides' "in the record" sections added on
 * 2026-12-09 (LifeRecord, UsListingRecord, AsxCompaniesList): server
 * components that print the platform's own figures into a guide's HTML.
 * No imports, so a unit test can load it from a data URL.
 */

export const RECORD_API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/** Six hours, as the endpoints cache their day. */
export const RECORD_REVALIDATE = 21600;

export type RecordCompany = {
  id: number;
  name: string;
  slug: string | null;
  ticker: string | null;
  exchange: string | null;
};

const EXCHANGE: Record<string, string> = {
  tsxv: "TSXV",
  tsx: "TSX",
  cse: "CSE",
  asx: "ASX",
  nyse_american: "NYSE American",
  nyse: "NYSE",
  nasdaq: "NASDAQ",
};

/** "TSXV" for "tsxv"; an exchange not listed is printed in capitals. */
export function exchangeLabel(exchange: string | null | undefined): string {
  if (!exchange) return "";
  return EXCHANGE[exchange.toLowerCase()] || exchange.toUpperCase();
}

/** "(TSXV: NBX)" or "" when either part is missing. */
export function listingNote(c: {
  exchange: string | null;
  ticker: string | null;
}): string {
  const exch = exchangeLabel(c.exchange);
  return exch && c.ticker ? ` (${exch}: ${c.ticker})` : "";
}

/** "C$338.4 million", "C$1,204 million" from dollars. */
export function cadMillions(x: number): string {
  const m = x / 1_000_000;
  return `C$${m >= 100 ? Math.round(m).toLocaleString("en-US") : m.toFixed(1)} million`;
}

/** "C$4.2M" or "C$850K" from dollars. */
export function cadAmount(x: number): string {
  return x >= 1_000_000
    ? `C$${(x / 1_000_000).toFixed(1)}M`
    : `C$${Math.round(x / 1000).toLocaleString("en-US")}K`;
}

/** Two decimals unless the price has a third (C$0.035, C$0.233). */
export function cadPrice(x: number): string {
  const two = x.toFixed(2);
  return `C$${Number(two) === x ? two : x.toFixed(3)}`;
}

export function wholePct(x: number): string {
  return `${Math.round(x)}%`;
}

/** "December 9, 2026" from "2026-12-09", read as a calendar day. */
export function longDate(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  });
}

/** "1 round", "4 rounds". */
export function plural(n: number, one: string, many?: string): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : (many ?? `${one}s`)}`;
}
