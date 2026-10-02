/**
 * Types and helpers for the company profile's Management and Financial
 * Statements tabs (backend: core/views/company_tabs.py). Fetching, dates and
 * money go through the same helpers as the Insiders tab (lib/insiders), so
 * one page formats one way.
 */

export {
  fetchInsiderJson as fetchTabJson,
  formatDate,
  formatMoney,
  moneyPrefix,
} from "@/lib/insiders";

export type PersonGroup = "management" | "board" | "technical" | "advisor";

export interface CompanyPerson {
  id: number;
  name: string;
  title: string;
  credentials: string | null;
  group: PersonGroup;
  is_director: boolean;
  biography: string | null;
  photo_url: string | null;
  linkedin_url: string | null;
  is_locked: boolean;
}

/** A release announcing a management or board change (newest first, 180 days). */
export interface ManagementNews {
  id: number;
  title: string;
  /** Eastern date, YYYY-MM-DD. */
  release_date: string;
  url: string;
}

export interface CompanyManagement {
  company: { name: string; website: string };
  people: CompanyPerson[];
  /** When the cards were last confirmed against the site (a failed read confirms nothing). */
  last_checked: string | null;
  /** The same moment as an Eastern date, comparable with release_date. */
  last_checked_date: string | null;
  /** A read saw someone possibly join or leave, and the recheck that would confirm it is due within days. */
  change_pending: boolean;
  /** False once the company is switched off in admin: its site is not checked again. */
  checks_enabled: boolean;
  /** The team page is being re-read every two days after management news (watch_until ahead). */
  news_watch: boolean;
  /** What the last read found ('no_page', 'no_people', 'failed' ...); null before any read. */
  last_read_outcome: string | null;
  /** That read's Eastern date, YYYY-MM-DD. */
  last_read_date: string | null;
  source_urls: string[];
  recent_changes: ManagementNews[];
  is_locked: boolean;
  locked_count: number;
}

export interface FinancialFiling {
  id: number;
  doc_kind: string;
  doc_kind_label: string;
  fiscal_year: number | null;
  period_end: string | null;
  period_label: string;
  /** One row per key: a statement and its MD&A share it. */
  period_key: string;
  /** The row's label: the most specific among the key's filings. */
  period_name: string;
  is_annual: boolean;
  includes_mda: boolean;
  source_url: string;
}

export interface LatestBalanceSheet {
  period_end: string | null;
  period_label: string;
  doc_kind_label: string;
  source_url: string;
  /** Null below Prospector. */
  cash: number | null;
  working_capital: number | null;
  total_current_assets: number | null;
  total_current_liabilities: number | null;
  currency: string | null;
}

export interface CompanyFinancialStatements {
  /** Newest first by fiscal year, quarter and period end. */
  filings: FinancialFiling[];
  latest_balance_sheet: LatestBalanceSheet | null;
  /** The balance-sheet figures are withheld (the filings never are). */
  is_locked: boolean;
}

/** "Jane Doe" -> "JD", for the avatar when a site has no headshot. */
export function initials(name: string): string {
  const words = name
    .replace(/\(.*?\)/g, " ")
    .split(/\s+/)
    .filter(Boolean);
  if (!words.length) return "?";
  const first = words[0][0] || "";
  const last = words.length > 1 ? words[words.length - 1][0] || "" : "";
  return (first + last).toUpperCase();
}
