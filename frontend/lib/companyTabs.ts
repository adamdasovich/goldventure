/**
 * Types and helpers for the company profile's Management and Financial
 * Statements tabs (backend: core/views/company_tabs.py). Both payloads carry
 * the Prospector gate's meta keys; below that tier rows keep their shape with
 * the withheld fields null and `is_locked` set.
 */

import { apiFetch } from "@/lib/api";

export interface TabGate {
  is_locked: boolean;
  required_tier: string;
  preview_count: number;
  locked_count: number;
  user_tier: string;
}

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
  source_url: string;
  is_locked: boolean;
}

/** A release announcing a management or board change (newest first, 180 days). */
export interface ManagementNews {
  id: number;
  title: string;
  release_date: string;
  url: string;
}

export interface CompanyManagement extends TabGate {
  company: { id: number; name: string; slug: string; website: string };
  people: CompanyPerson[];
  last_checked: string | null;
  source_urls: string[];
  recent_changes: ManagementNews[];
}

export interface FinancialFiling {
  id: number;
  doc_kind: string;
  doc_kind_label: string;
  fiscal_year: number | null;
  fiscal_quarter: number | null;
  period_end: string | null;
  period_label: string;
  /** One period per key: the label, plus the period end when the label
   *  names two periods (a year-end change). Grouped and gated by it. */
  period_key: string;
  is_annual: boolean;
  includes_mda: boolean;
  source_url: string | null;
  is_locked: boolean;
}

export interface LatestBalanceSheet {
  /** Null, with source_url, below Prospector unless the filing is free. */
  filing_id: number | null;
  period_end: string | null;
  period_label: string;
  doc_kind: string;
  doc_kind_label: string;
  source_url: string | null;
  cash: number | null;
  working_capital: number | null;
  total_current_assets: number | null;
  total_current_liabilities: number | null;
  currency: string | null;
}

export interface CompanyFinancialStatements extends TabGate {
  company: { id: number; name: string; slug: string; website: string };
  filings: FinancialFiling[];
  latest_balance_sheet: LatestBalanceSheet | null;
}

export function fetchTabJson<T>(path: string, signal: AbortSignal): Promise<T> {
  return apiFetch<T>(path, { signal });
}

/** "Sep 30, 2026"; a bare YYYY-MM-DD is read as a local date. */
export function formatDay(v: string | null | undefined): string {
  if (!v) return "";
  const d = new Date(v.length === 10 ? `${v}T00:00:00` : v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toLocaleDateString("en-CA", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/** C$ for CAD (and an unstated currency, which on these filings is almost
 *  always Canadian dollars), US$ for USD, else the ISO code. */
export function statementPrefix(currency: string | null | undefined): string {
  const c = (currency || "").toUpperCase();
  if (!c || c === "CAD") return "C$";
  if (c === "USD") return "US$";
  return `${c} `;
}

/** 12_400_000 -> "C$12.4M"; negatives keep a real minus sign. */
export function formatStatementMoney(
  v: number | null | undefined,
  currency: string | null | undefined,
): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const prefix = statementPrefix(currency);
  const sign = v < 0 ? "−" : "";
  const abs = Math.abs(v);
  if (abs >= 1_000_000_000)
    return `${sign}${prefix}${(abs / 1_000_000_000).toFixed(2)}B`;
  if (abs >= 1_000_000)
    return `${sign}${prefix}${(abs / 1_000_000).toFixed(abs >= 10_000_000 ? 1 : 2)}M`;
  if (abs >= 1_000) return `${sign}${prefix}${(abs / 1_000).toFixed(0)}K`;
  return `${sign}${prefix}${abs.toFixed(0)}`;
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
