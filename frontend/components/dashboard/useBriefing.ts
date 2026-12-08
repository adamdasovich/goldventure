"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { dashboardAPI } from "@/lib/api";
import { trackDashboard } from "@/lib/analytics";
import { BRIEFING_EMAIL_ENABLED_EVENT } from "@/components/WatchEmailPrompt";

/* ---------- the daily-briefing response (views/dashboard.py) ---------- */

/** One company's closes read at the briefing's session
 *  (core/briefing_prices.py). */
export interface PriceBlock {
  latest: number;
  currency: string;
  /** The date of `latest`: the session's, or an earlier day for a company
   *  that did not trade in it. */
  as_of: string;
  /** The change over the briefing's window, from the close of `week_from`. */
  change_pct: number | null;
  week_from?: string | null;
  /** The session's move against the close before it; null for a company
   *  that did not trade in the session. */
  day_change_pct?: number | null;
  previous_date?: string | null;
  traded_in_session?: boolean;
}
export interface NewsItem {
  title: string;
  /** The release's Haiku summary; "" where none has been written. */
  summary?: string;
  date: string;
  type: string;
  release_type: string;
  url: string;
  is_material: boolean;
}
export interface FinancingItem {
  type: string;
  amount_usd: number;
  status: string;
  date: string;
}
export interface DocItem {
  title: string;
  type: string;
  date: string | null;
}
export interface InsiderItem {
  date: string | null;
  insider: string;
  relationship: string;
  category: string;
  is_buy: boolean;
  value: number | null;
  units: number | null;
  currency: string;
}
export interface InsiderBlock {
  items: InsiderItem[];
  cluster?: {
    insiders: number;
    filings: number;
    value: number | null;
    first_date: string;
    last_date: string;
  } | null;
  buy_count: number;
  sell_count: number;
  placement_count: number;
  buy_value: number;
  sell_value: number;
  net_value: number;
}
/** The insider conviction score (core/insider_conviction.py): 0-100, 50
 *  is no lean. The profile's free teaser; the breakdown stays there. */
export interface Conviction {
  score: number;
  label: string | null;
  window_days: number;
}
/** The company's week against its own JMI index (core/index_briefing.py). */
export interface VsIndex {
  code: string;
  name: string;
  short_name: string;
  from: string;
  to: string;
  company_pct: number;
  index_pct: number;
  small_sample: boolean;
}
/** One JMI index on the briefing's strip. */
export interface IndexRow {
  code: string;
  name: string;
  short_name: string;
  date: string;
  level: number;
  day_change_pct: number | null;
  week_change_pct: number | null;
  since_base_pct: number | null;
  /** "1,000 on March 2, 2026", from the index's own base fields. */
  base_label: string;
  members: number;
  small_sample: boolean;
  status: string;
  is_new: boolean;
}
export interface CompanyBlock {
  company_id: number;
  slug?: string | null;
  name: string;
  ticker: string;
  price: PriceBlock | null;
  news: NewsItem[];
  financings: FinancingItem[];
  documents: DocItem[];
  insider?: InsiderBlock;
  conviction?: Conviction | null;
  index?: VsIndex | null;
  activity_score: number;
  has_activity: boolean;
}
export interface Mover {
  company_id: number;
  slug?: string | null;
  ticker: string;
  name: string;
  change_pct: number;
}
export interface Stats {
  /** Up and down in the last session, among the companies that traded. */
  day_up?: number;
  day_down?: number;
  no_trade_count?: number;
  /** Up and down over the briefing's window. */
  movers_up: number;
  movers_down: number;
  news_count: number;
  financing_count: number;
  document_count: number;
  insider_buy_count?: number;
  insider_sell_count?: number;
  insider_net_value?: number;
  insider_cluster_count?: number;
  top_insider_buyer?: {
    ticker: string;
    name: string;
    value: number;
    buy_count: number;
  } | null;
  active_company_count: number;
  top_gainer: Mover | null;
  top_loser: Mover | null;
}
/** Read fresh on every request (outside the briefing's 30-minute cache):
 *  what the "Start here" block and the staged hints go by. */
export interface Onboarding {
  watch_count: number;
  email_briefing_enabled: boolean;
  /** The evening alerts digest (2026-12-08; absent from older responses). */
  email_alerts_enabled?: boolean;
  has_dialogue: boolean;
  briefing_emails_received: number;
  account_age_days: number;
  user_type: string;
  first_company: { id: number; name: string } | null;
}
/** A new feature the briefing introduces, for 30 days from its launch and
 *  only until the member has used it (core/views/dashboard._announcements). */
export interface Announcement {
  key: string;
  title: string;
  text: string;
  href: string;
  cta: string;
}
export interface Briefing {
  has_watchlist: boolean;
  date: string;
  last_visit: string | null;
  email_briefing_enabled?: boolean;
  email_weekly_industry_report_enabled?: boolean;
  window_days: number;
  /** The last completed session: the day every price on the briefing is
   *  read at. */
  session_date?: string | null;
  /** After the bell and before the day's closes are stored (servers from
   *  2026-12-04): the page names the day its figures are from. */
  closes_pending?: boolean;
  watchlist_name: string;
  company_count: number;
  headline: string | null;
  /** One dry line over the headline, a fixed template filled with this
   *  briefing's own counts (core/briefing_opener.py, 2026-12-08); null when
   *  no template's condition holds. */
  opener?: { key: string; text: string } | null;
  stats: Stats;
  companies: CompanyBlock[];
  indexes?: IndexRow[];
  onboarding?: Onboarding;
  announcements?: Announcement[];
}

export type EmailKind = "briefing" | "weekly_report";

/**
 * The dashboard's one briefing request, shared by the heading, the "Start
 * here" block, the movers strip and the briefing card.
 *
 * daily_briefing moves the "last visit" marker on every call, so it is
 * called once per load; a refresh after a watchlist change would otherwise
 * report the visit as "earlier today". The marker the FIRST response
 * carried is kept for the heading and never replaced by a refresh.
 *
 * The two email switches live here too: the "Start here" step and the
 * briefing card show the same Saturday opt-in and must agree.
 */
export function useBriefing() {
  const { accessToken } = useAuth();
  const [briefing, setBriefing] = useState<Briefing | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [firstLastVisit, setFirstLastVisit] = useState<
    { value: string | null } | undefined
  >(undefined);
  const [briefingEmail, setBriefingEmail] = useState(false);
  const [weeklyEmail, setWeeklyEmail] = useState(true);
  const [emailBusy, setEmailBusy] = useState<EmailKind | null>(null);

  // State is set only in the response handlers, so the effect below can
  // start the request without a synchronous state update.
  const refresh = useCallback(() => {
    if (!accessToken) return Promise.resolve();
    return dashboardAPI
      .dailyBriefing(accessToken)
      .then((raw) => {
        const res = raw as Briefing;
        setBriefing(res);
        setError(null);
        setFirstLastVisit((prev) => prev ?? { value: res.last_visit });
        setBriefingEmail(!!res.email_briefing_enabled);
        // Opt-out: on unless the reader turned it off.
        setWeeklyEmail(res.email_weekly_industry_report_enabled !== false);
      })
      .catch((e) => {
        setError(
          e instanceof Error && e.message
            ? e.message
            : "Couldn't load your briefing.",
        );
      })
      .finally(() => setLoading(false));
  }, [accessToken]);

  /* Once per page load, when the session is there. refresh is rebuilt on
     every token change, and the hourly token refresh re-running this
     fetch moved last_briefing_seen while the reader was away, so the
     badge and the next visit's "since your last visit" lost that time.
     Explicit refreshes (after a watchlist change) still go through. */
  const fetchedOnce = useRef(false);
  useEffect(() => {
    if (fetchedOnce.current || !accessToken) return;
    fetchedOnce.current = true;
    refresh();
  }, [accessToken, refresh]);

  // The first-Watch email offer (components/WatchEmailPrompt.tsx) can turn
  // the Saturday email on while the dashboard is open.
  useEffect(() => {
    const onEnabled = () => setBriefingEmail(true);
    window.addEventListener(BRIEFING_EMAIL_ENABLED_EVENT, onEnabled);
    return () =>
      window.removeEventListener(BRIEFING_EMAIL_ENABLED_EVENT, onEnabled);
  }, []);

  /** Set one email on or off: optimistic, reverted on failure. */
  const setEmail = useCallback(
    async (kind: EmailKind, enabled: boolean) => {
      if (!accessToken || emailBusy) return;
      const apply = kind === "briefing" ? setBriefingEmail : setWeeklyEmail;
      apply(enabled);
      setEmailBusy(kind);
      try {
        if (kind === "briefing") {
          await dashboardAPI.setBriefingEmail(enabled, accessToken);
        } else {
          await dashboardAPI.setWeeklyReportEmail(enabled, accessToken);
        }
        trackDashboard("email_toggle", { email: kind, enabled });
      } catch {
        apply(!enabled);
      } finally {
        setEmailBusy(null);
      }
    },
    [accessToken, emailBusy],
  );

  return {
    briefing,
    loading,
    error,
    refresh,
    /** The visit marker as this page load found it; undefined until the
     *  first response, null on a first visit. */
    lastVisit: firstLastVisit?.value,
    briefingEmail,
    weeklyEmail,
    emailBusy,
    setEmail,
  };
}
