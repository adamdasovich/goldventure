/**
 * Insider activity (SEDI filings via TMX Money): API shapes and formatters
 * shared by the company profile tab, the /insiders board and the admin
 * coverage page.
 *
 * Gating: both public endpoints are Prospector features. Below that tier the
 * backend redacts the summary windows (30-day counts survive as a teaser) and
 * stubs every filing / board row past `preview_count` down to its identity
 * fields with `is_locked: true`. During the beta every signed-in user is
 * Prospector, so nothing is locked; the UI still renders the locked state
 * from the payload so lifting the beta needs no frontend change.
 *
 * Money: every dollar figure is Canadian dollars only. Filings priced in
 * another currency are counted in rows and units and reported as
 * `foreign_count`, never added into a CAD total.
 */

import { apiFetch } from "@/lib/api";

export interface InsiderFiling {
  id: number;
  company?: number;
  tmx_transaction_id?: number | null;
  insider_name: string | null;
  insider_number?: string | null;
  relationship: string | null;
  ownership_type: string | null;
  transaction_date: string | null;
  filing_date: string | null;
  transaction_type: string | null;
  category: string | null;
  category_label: string | null;
  security_designation: string | null;
  underlying_security: string | null;
  amount: string | null;
  unit_price: string | null;
  price_currency: string | null;
  market_value: string | null;
  balance_after: string | null;
  is_amendment: boolean | null;
  is_acquisition: boolean | null;
  is_locked?: boolean;
}

export interface InsiderSide {
  count: number | null;
  units: string | number | null;
  value: string | number | null;
  insiders: number | null;
  foreign_count: number | null;
}

export interface InsiderWindow {
  buys: InsiderSide;
  sells: InsiderSide;
  net_units: string | number | null;
  net_value: string | number | null;
  placements: {
    count: number | null;
    value: string | number | null;
    insiders: number | null;
    foreign_count: number | null;
  };
  /** Shares an insider bought privately from another holder, not from the
   *  issuer (not a placement). Absent on a locked window. */
  private_purchases?: {
    count: number | null;
    value: string | number | null;
    insiders: number | null;
    foreign_count: number | null;
  };
}

/** Two or more insiders buying on the open market within ten days. */
export interface InsiderCluster {
  company_id: number;
  company_name: string;
  company_slug?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
  insiders: number;
  filings: number;
  /** Null below Prospector. */
  value: number | null;
  first_date: string;
  last_date: string;
  /** Null below Prospector. */
  names: string[] | null;
}

/** Conviction score, 0-100 with 50 neutral; components only above the gate. */
export interface InsiderConviction {
  score: number;
  label: string;
  window_days: number;
  as_of: string;
  components?: Record<string, number>;
  notes?: Record<string, string>;
  inputs?: Record<string, number | null>;
}

export const CONVICTION_COMPONENT_LABELS: Record<string, string> = {
  flow: "Net buying vs the float",
  executive: "CEO or CFO trading",
  repeat: "Repeat buyers or sellers",
  cluster: "Cluster buy",
  timing: "Timing vs the 52-week range",
  breadth: "Number of buyers or sellers",
};

export function convictionTone(score: number | null | undefined): string {
  if (score == null) return "text-slate-500";
  if (score >= 60) return "text-emerald-300";
  if (score <= 40) return "text-rose-300";
  return "text-slate-200";
}

export interface InsiderPriceTrade {
  date: string;
  is_buy: boolean;
  price: number | null;
  units: number | null;
  value: number | null;
  insider: string | null;
  insider_number: string | null;
}

export interface InsiderPriceSeries {
  prices: [string, number | null][];
  trades: InsiderPriceTrade[];
  avg_buy_price: number | null;
  avg_sell_price: number | null;
  current_price: number | null;
  low_52w: number | null;
  high_52w: number | null;
  currency: string;
}

export interface InsiderSummary {
  filings_count: number;
  latest_transaction_date: string | null;
  currencies: string[];
  windows: Record<string, InsiderWindow | null>;
  cluster?: InsiderCluster | null;
  conviction?: InsiderConviction | null;
}

export interface InsiderPersonCompany {
  company_id: number;
  company_name: string;
  company_slug: string | null;
  ticker_symbol: string | null;
  exchange: string | null;
  listed: boolean;
  relationship: string | null;
  filings: number;
  buy_count: number;
  sell_count: number;
  placement_count: number;
  buy_value: number | null;
  sell_value: number | null;
  net_value: number | null;
  first_date: string | null;
  last_date: string | null;
}

export interface InsiderPerson {
  insider_number: string;
  name: string;
  other_names: string[];
  companies: InsiderPersonCompany[];
  totals: {
    filings: number;
    companies: number;
    buy_count: number;
    sell_count: number;
    buy_value: number | null;
    sell_value: number | null;
    net_value: number | null;
    first_date: string | null;
    last_date: string | null;
  };
  filings: (InsiderFiling & {
    company_name?: string;
    company_slug?: string | null;
    ticker_symbol?: string | null;
  })[];
  total_filings: number;
  user_tier: string;
  source: { name: string; url: string };
  is_locked?: boolean;
  locked_count?: number;
}

export interface InsiderPeopleRow {
  insider_number: string | null;
  name: string;
  filings: number | null;
  companies: number | null;
  buy_count: number | null;
  sell_count: number | null;
  buy_value: number | null;
  sell_value: number | null;
  net_value: number | null;
  last_date: string | null;
  first_date: string | null;
  is_locked?: boolean;
}

export interface InsiderPeopleIndex {
  days: number;
  count: number;
  people: InsiderPeopleRow[];
  is_locked?: boolean;
  locked_count?: number;
}

export interface CompanyInsiderActivity {
  company: {
    id: number;
    name: string;
    slug: string;
    ticker_symbol: string;
    exchange: string;
  };
  coverage: {
    status:
      "pending" | "covered" | "no_data" | "no_symbol" | "error" | "disabled";
    tmx_symbol: string;
    last_fetch_at: string | null;
    latest_filing_date: string | null;
  };
  summary: InsiderSummary;
  /** Present when requested with `series=1`. */
  series?: InsiderPriceSeries | null;
  filings: InsiderFiling[];
  /** On record for the company, whatever filter is applied. */
  total_filings: number;
  /** What the current category filter left. */
  matching_filings?: number;
  user_tier: string;
  source: { name: string; url: string };
  is_locked?: boolean;
  required_tier?: string;
  preview_count?: number;
  locked_count?: number;
}

export interface InsiderBoardRow {
  company_id: number;
  company_name: string;
  company_slug: string;
  ticker_symbol: string;
  exchange: string;
  buy_count: number | null;
  sell_count: number | null;
  buy_units: string | number | null;
  sell_units: string | number | null;
  buy_value: string | number | null;
  sell_value: string | number | null;
  net_value: string | number | null;
  buyers: number | null;
  sellers: number | null;
  /** Distinct people; a person who both bought and sold counts once. */
  insiders: number | null;
  conviction_score?: number | null;
  foreign_count: number | null;
  last_transaction_date: string | null;
  is_locked?: boolean;
}

export interface InsiderBoard {
  days: number;
  count: number;
  companies_covered: number;
  as_of: string | null;
  buyers: InsiderBoardRow[];
  sellers: InsiderBoardRow[];
  cluster_buys?: InsiderCluster[];
  user_tier: string;
  preview_count: number;
  source: { name: string; url: string };
  is_locked?: boolean;
  locked_count?: number;
}

/**
 * One fetch for both insider surfaces, through the site's apiFetch: the
 * stored token is attached (so the backend can apply the Prospector gate),
 * an expired token is refreshed or the call retried anonymously, and any
 * non-2xx throws.
 */
export function fetchInsiderJson<T>(
  path: string,
  signal: AbortSignal,
): Promise<T> {
  return apiFetch<T>(path, { signal });
}

/** 90-day open-market summary attached to directory rows and peer tables. */
export interface InsiderActivitySummary {
  days: number;
  buy_count: number;
  sell_count: number;
  buy_value: number | null;
  sell_value: number | null;
  net_value: number | null;
  insiders: number;
  foreign_count: number;
  last_trade: string | null;
  direction: "buying" | "selling" | "mixed" | null;
  conviction_score?: number | null;
}

/** Insider take-up of one financing round (placement filings). */
export interface InsiderParticipation {
  value: number | null;
  units: number | null;
  insiders: number;
  filings: number;
  share_of_round: number | null;
  foreign_count: number;
  first_date: string;
  last_date: string;
}

/** "Insiders took C$120K (12% of the round, 3 insiders)". */
export function participationLabel(
  p: InsiderParticipation | null | undefined,
): string {
  if (!p) return "";
  const share =
    p.share_of_round != null
      ? `${Math.round(p.share_of_round * 100)}% of the round, `
      : "";
  return `Insiders took ${formatMoney(p.value)} (${share}${p.insiders} insider${p.insiders === 1 ? "" : "s"})`;
}

/** A compact filing as the briefing, tools and calendar list it. */
export interface InsiderEvent {
  id: number;
  company_id: number;
  date: string | null;
  filing_date: string | null;
  insider: string;
  relationship: string;
  category: string;
  transaction_type: string;
  security: string;
  units: number | null;
  unit_price: number | null;
  currency: string;
  value: number | null;
  is_buy: boolean;
}

export const WINDOW_OPTIONS: { key: string; label: string }[] = [
  { key: "30", label: "30 days" },
  { key: "90", label: "90 days" },
  { key: "365", label: "1 year" },
];

export const CATEGORY_FILTERS: { key: string; label: string }[] = [
  { key: "", label: "All filings" },
  { key: "open_market", label: "Open market" },
  { key: "private", label: "Placements" },
  { key: "grant", label: "Grants" },
  { key: "exercise", label: "Exercises" },
  { key: "buyback", label: "Buybacks" },
];

export function num(v: string | number | null | undefined): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

/** Totals are always Canadian dollars; "C$" is the only prefix they take. */
export const CAD = "C$";

/** Prefix for a single filing's own currency: C$, US$, or the ISO code. */
export function moneyPrefix(currency?: string | null): string {
  const c = (currency || "").toUpperCase();
  if (!c || c === "CAD") return CAD;
  if (c === "USD") return "US$";
  return `${c} `;
}

export function formatMoney(
  v: string | number | null | undefined,
  prefix = CAD,
  compact = true,
): string {
  const n = num(v);
  if (n === null) return "—";
  const sign = n < 0 ? "−" : "";
  const abs = Math.abs(n);
  // Units are chosen on the rounded value: 999,600 is "1.00M", not "1000K".
  if (compact && abs >= 999_500_000)
    return `${sign}${prefix}${(abs / 1_000_000_000).toFixed(2)}B`;
  if (compact && abs >= 999_500) {
    const m = abs / 1_000_000;
    return `${sign}${prefix}${m.toFixed(m >= 9.995 ? 1 : 2)}M`;
  }
  if (compact && abs >= 10_000)
    return `${sign}${prefix}${(abs / 1_000).toFixed(0)}K`;
  return `${sign}${prefix}${abs.toLocaleString("en-CA", {
    maximumFractionDigits: abs < 100 ? 2 : 0,
  })}`;
}

/** "3 filings in another currency not in the totals", or "" when none. */
export function foreignNote(count: number | null | undefined): string {
  if (!count) return "";
  return `${count} filing${count === 1 ? "" : "s"} in another currency not in the totals`;
}

export function formatUnits(
  v: string | number | null | undefined,
  signed = false,
): string {
  const n = num(v);
  if (n === null) return "—";
  const s = Math.abs(n).toLocaleString("en-CA", { maximumFractionDigits: 0 });
  if (!signed) return s;
  return n > 0 ? `+${s}` : n < 0 ? `−${s}` : s;
}

export function formatPrice(
  v: string | number | null | undefined,
  currency?: string | null,
): string {
  const n = num(v);
  if (n === null) return "—";
  const p = moneyPrefix(currency);
  return `${p}${n.toLocaleString("en-CA", {
    minimumFractionDigits: 2,
    maximumFractionDigits: n < 1 ? 4 : 2,
  })}`;
}

export function formatDate(v: string | null | undefined): string {
  if (!v) return "—";
  const d = new Date(v.length === 10 ? `${v}T00:00:00` : v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toLocaleDateString("en-CA", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/** "Director of Issuer" -> "Director"; keeps anything unfamiliar as-is. */
export function shortRelationship(rel: string | null | undefined): string {
  if (!rel) return "";
  return rel
    .replace(/ of Issuer$/i, "")
    .replace(/^Senior Officer$/i, "Officer")
    .replace(/^10% Security Holder$/i, "10% holder")
    .replace(
      /^Deemed Insider - 6 Months before becoming Insider$/i,
      "Deemed insider",
    )
    .replace(
      /^Director or Senior Officer of 10% Security Holder$/i,
      "Officer of 10% holder",
    );
}
