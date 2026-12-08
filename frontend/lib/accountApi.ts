/**
 * Clients for the dashboard's personal endpoints and the account
 * notification settings (backend/core/views/dashboard.py and
 * backend/core/views/account_notifications.py). Built on apiFetch, which
 * attaches the stored session token and refreshes it on a 401.
 */
import { apiFetch } from "@/lib/api";

/* ---------- notification settings ---------- */

export interface AlertPreferences {
  news: boolean;
  financings: boolean;
  insiders: boolean;
  /** A new technical report or financial filing (since 2026-12-02; absent
   *  from an older API, read as on). */
  documents?: boolean;
  /** Close-to-close move that triggers a price alert; null = none. */
  price_move_pct: number | null;
}

export interface NotificationSettings {
  /** Saturday watchlist briefing (opt-in). */
  email_briefing_enabled: boolean;
  /** Friday industry report (on unless turned off). */
  email_weekly_industry_report_enabled: boolean;
  /** Daily watchlist alerts digest (opt-in). */
  email_alerts_enabled: boolean;
  alert_preferences: AlertPreferences;
}

export type NotificationSettingsPatch = Partial<
  Omit<NotificationSettings, "alert_preferences">
> & { alert_preferences?: Partial<AlertPreferences> };

/** The past seven days at the reader's watched companies, counts per
 *  company, busiest first (three at most): what the emails would have said
 *  (core/snapshot_watchlist.preview). */
export interface EmailWeekPreview {
  watched: number;
  /** Companies with anything recorded in the window. */
  active: number;
  window_days: number;
  companies: {
    company_id: number;
    name: string;
    ticker: string;
    /** "2 releases · 1 insider buy" */
    line: string;
  }[];
}

export const notificationsAPI = {
  get: () => apiFetch<NotificationSettings>("/account/notifications/"),
  preview: () => apiFetch<EmailWeekPreview>("/account/notifications/preview/"),
  /** Any subset; alert_preferences is merged server-side. */
  update: (patch: NotificationSettingsPatch) =>
    apiFetch<NotificationSettings>("/account/notifications/", {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
};

/* ---------- dashboard extras ---------- */

export interface SuggestedCompany {
  id: number;
  slug?: string | null;
  name: string;
  ticker: string;
  exchange: string;
  market_cap_usd: number | null;
}

export interface SinceLastVisit {
  count: number;
  since: string | null;
}

export const dashboardExtrasAPI = {
  /** The largest companies whose main commodity is `commodity` (a
   *  Project.COMMODITY_TYPES key: gold, silver, copper, ...). */
  suggestions: (commodity: string, limit = 6) =>
    apiFetch<{ commodity: string; companies: SuggestedCompany[] }>(
      `/dashboard/suggestions/?${new URLSearchParams({
        commodity,
        limit: String(limit),
      }).toString()}`,
    ),
  /** New releases, financings and insider filings at watched companies
   *  since the dashboard was last opened. Never moves that marker. */
  sinceLastVisit: () =>
    apiFetch<SinceLastVisit>("/dashboard/since-last-visit/"),
};

/* ---------- open financings (the broker panel) ---------- */

export interface OpenFinancingRow {
  id: number;
  company_id: number;
  company_slug?: string | null;
  company_name: string;
  company_ticker: string;
  company_exchange?: string | null;
  financing_type_display: string;
  amount_raised_usd: string | null;
  announced_date: string | null;
  is_locked: boolean;
}

export const openFinancingsAPI = {
  /** Newest first, only the first `limit` rows built server-side. */
  recent: (limit = 5) =>
    apiFetch<{ results: OpenFinancingRow[]; total_count: number }>(
      `/open-financings/?sort_by=announced_date&sort_order=desc&limit=${limit}`,
    ),
};
