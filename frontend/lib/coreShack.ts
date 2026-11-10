/**
 * The Core Shack: the paid featured-company card. Types, API, copy.
 *
 * The humour is in the frame (Socrates' label lines), never in a claim: the
 * company's words are its headline and pitch, both plain; the rest of the
 * card is the platform's own data.
 */

import { apiFetch } from "@/lib/api";

export interface CoreShackCompany {
  id: number;
  name: string;
  slug?: string | null;
  ticker?: string | null;
  exchange?: string | null;
  logo?: string | null;
  website?: string | null;
  url: string;
}

export interface CoreShackStat {
  key: string;
  label: string;
  value: string;
  note: string;
}

export interface CoreShackCard {
  id: number;
  status: "live" | "scheduled" | "past" | "off";
  start_date: string;
  end_date: string;
  company: CoreShackCompany;
  headline: string;
  pitch: string;
  /** The profile page: where the primary button goes. */
  profile_url: string;
  /** Optional second link (a deck, a presentation), null when unset. */
  cta: { label: string; url: string } | null;
  disclosure: string;
  image_url: string | null;
  video_url: string | null;
  filings: { note: string; url: string } | null;
  price: {
    close: number | null;
    change_percent: number | null;
    currency: string;
    date: string | null;
  };
  stats: CoreShackStat[];
  dossier: {
    latest_release: { title: string; date: string; type: string; url: string } | null;
    last_financing: {
      amount: number | null;
      amount_text: string;
      type: string;
      status: string;
      is_closed: boolean;
      announced_date: string | null;
      closing_date: string | null;
      price_per_share: number | null;
      url: string;
    } | null;
    flagship: {
      id: number;
      name: string;
      stage: string;
      stage_code: string;
      commodity: string;
      url: string;
    } | null;
    insiders: {
      net_value: number | null;
      buy_count: number;
      sell_count: number;
      insiders_buying: number;
      filings_count: number;
      url: string;
    };
    next_event: { label: string; date: string; url: string | null } | null;
    releases_90d: number;
  };
  ask_socrates_url: string;
}

export interface CoreShackArchiveRow {
  id: number;
  start_date: string;
  end_date: string;
  headline: string;
  company: CoreShackCompany;
}

export interface CoreShackAdminRow {
  id: number;
  status: "live" | "scheduled" | "past" | "off";
  company: CoreShackCompany & { website?: string | null };
  headline: string;
  pitch: string;
  cta_label: string;
  cta_url: string;
  start_date: string;
  end_date: string;
  is_active: boolean;
  paid_by: CoreShackPaidBy;
  disclosure_text: string;
  image_url: string;
  video_url: string;
  stats: string[];
  event_label: string;
  event_date: string | null;
  event_url: string;
  flagship_project: number | null;
  filings_note: string;
  filings_url: string;
  created_at: string;
  updated_at: string;
}

export type CoreShackPaidBy = "invoice" | "company_plan" | "unpaid";

/** The annual company plan's Core Shack weeks this plan year
 * (backend core/advertising.py plan_weeks). */
export interface CoreShackPlanWeeks {
  eligible: boolean;
  reason: string;
  period_start: string | null;
  period_end: string | null;
  included: number;
  used: number;
  remaining: number;
}

export interface CoreShackAdminList {
  results: CoreShackAdminRow[];
  stat_choices: { key: string; label: string }[];
  paid_by_choices?: { key: CoreShackPaidBy; label: string }[];
  limits: { headline: number; pitch: number; cta_label: number; filings_note: number };
}

export type CoreShackAdminBody = Partial<
  Omit<CoreShackAdminRow, "id" | "status" | "company" | "created_at" | "updated_at">
> & { company_id?: number };

export const coreShackAPI = {
  current: () => apiFetch<CoreShackCard | Record<string, never>>("/core-shack/current/"),
  archive: () => apiFetch<{ results: CoreShackArchiveRow[] }>("/core-shack/archive/"),
  admin: {
    list: () => apiFetch<CoreShackAdminList>("/admin/core-shack/"),
    create: (body: CoreShackAdminBody) =>
      apiFetch<CoreShackAdminRow>("/admin/core-shack/", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    update: (id: number, body: CoreShackAdminBody) =>
      apiFetch<CoreShackAdminRow>(`/admin/core-shack/${id}/`, {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    remove: (id: number) =>
      apiFetch<void>(`/admin/core-shack/${id}/`, { method: "DELETE" }),
    preview: (id: number) => apiFetch<CoreShackCard>(`/admin/core-shack/${id}/preview/`),
    projects: (companyId: number) =>
      apiFetch<{
        results: {
          id: number;
          name: string;
          project_stage: string;
          primary_commodity: string;
          is_flagship: boolean;
        }[];
      }>(`/admin/core-shack/projects/${companyId}/`),
    plan: (companyId: number, featureId?: number) =>
      apiFetch<CoreShackPlanWeeks>(
        `/admin/core-shack/plan/${companyId}/${featureId ? `?feature=${featureId}` : ""}`,
      ),
  },
};

/** Socrates' frame lines. He labels the shelf; he does not vouch for it. */
export const SHACK_FRAME_LINES: string[] = [
  "Socrates did not pick this company. Socrates is Greek, and dead. They paid for the shelf.",
  "This week in the Core Shack. The rocks are theirs; the numbers are ours.",
  "A company showing its core. The filings beside it are the platform's, and they stay.",
  "Paid for the position, not for the figures. Those came from the same tables as everything else here.",
];

export const SHACK_EYEBROW = "The Core Shack · Paid placement";

export function isCard(x: CoreShackCard | Record<string, never> | null | undefined): x is CoreShackCard {
  return !!x && typeof (x as CoreShackCard).id === "number";
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
