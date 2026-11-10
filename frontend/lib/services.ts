/**
 * Service and dealer directory, superuser side (Phase 1): types and API for
 * /admin/service-providers. Backend: backend/core/views/services_admin.py.
 */

import { apiFetch } from "@/lib/api";

export type ProviderKind = "service" | "dealer";

export interface ServiceProviderRow {
  id: number;
  name: string;
  kind: ProviderKind;
  website: string;
  domain: string;
  status: string;
  source: string;
  tier: string;
  categories: string[];
  mentions_12m: number | null;
  companies_12m: number | null;
  pending: number | null;
  alias_count: number | null;
  mentions_trusted_at: string | null;
  updated_at: string | null;
}

export interface ServiceAlias {
  id?: number;
  alias: string;
  case_sensitive: boolean;
}

export interface ServiceMentionRow {
  id: number;
  provider_id: number;
  provider_name: string;
  role: string;
  role_label: string;
  source: string;
  alias: string;
  evidence: string;
  mentioned_on: string;
  confidence: number;
  status: "pending" | "confirmed" | "rejected";
  company: { id: number; name: string; path: string };
  release: { id: number; title: string; url: string } | null;
  financing_id: number | null;
}

export interface OnboardingStep {
  status: string;
  summary: string;
  at: string;
}

export interface OnboardingRun {
  id: number;
  url: string;
  kind: string;
  publish: boolean;
  status: "queued" | "running" | "done" | "stopped" | "failed";
  steps: Record<string, OnboardingStep>;
  provider_id: number | null;
  provider_name: string | null;
  pages_read: string[];
  used_browser: boolean;
  cost_usd: number;
  error: string;
  notes: string[];
  created_at: string;
  finished_at: string | null;
}

export interface ServiceProviderDetail extends ServiceProviderRow {
  legal_name: string;
  logo_url: string;
  tagline: string;
  description: string;
  hq_city: string;
  hq_region: string;
  hq_country: string;
  listed_ticker: string;
  listed_exchange: string;
  general_email: string;
  phone: string;
  linkedin_url: string;
  inquiry_email: string;
  registration_note: string;
  employee_band: string;
  serves_worldwide: boolean;
  ciro_member: boolean;
  offers_retail_accounts: boolean;
  is_active: boolean;
  founded_year: number | null;
  qp_count: number | null;
  commodities: string[];
  service_regions: string[];
  registration_checked_at: string | null;
  aliases: ServiceAlias[];
  offerings: { name: string; category: string; description: string }[];
  offices: {
    name: string;
    city: string;
    region: string;
    country: string;
    is_head_office: boolean;
  }[];
  certifications: {
    standard: string;
    scope: string;
    number: string;
    issued_by: string;
    valid_until: string | null;
    verified: boolean;
  }[];
  recent_mentions: ServiceMentionRow[];
  runs: OnboardingRun[];
  news_url: string;
  releases_checked_at: string | null;
  release_count: number;
  releases: {
    id: number;
    title: string;
    url: string;
    date: string | null;
    chars: number;
    body_status: string;
  }[];
}

/** One firm in the firm-level review (GET /admin/services/review/). */
export interface ReviewCard {
  id: number;
  name: string;
  kind: ProviderKind;
  domain: string;
  trusted: boolean;
  pending_high: number;
  pending_low: number;
  confirmed: number;
  companies: number;
  roles: { role: string; label: string; n: number }[];
  aliases: string[];
  samples: ServiceMentionRow[];
  low: ServiceMentionRow[];
}

export interface ReviewQueue {
  cards: ReviewCard[];
  firms_to_decide: number;
  low_to_read: number;
  trusted_firms: number;
  threshold: number;
}

export interface ServiceCategoryNode {
  slug: string;
  name: string;
  kind: ProviderKind;
  children: { slug: string; name: string }[];
}

export const ONBOARDING_STEPS: { key: string; label: string }[] = [
  { key: "check_url", label: "Check the address" },
  { key: "read_site", label: "Read the site" },
  { key: "extract", label: "Extract" },
  { key: "save", label: "Save" },
  { key: "aliases", label: "Aliases" },
  { key: "mentions", label: "Back-fill mentions" },
  { key: "releases", label: "Its own posts" },
  { key: "dealer_checks", label: "Dealer checks" },
];

export const servicesAdminAPI = {
  providers: (params: { q?: string; kind?: string; status?: string } = {}) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v) as [string, string][],
    ).toString();
    return apiFetch<{
      results: ServiceProviderRow[];
      mention_totals: { pending: number; confirmed: number; rejected: number };
      statuses: { key: string; label: string }[];
    }>(`/admin/services/providers/${qs ? `?${qs}` : ""}`);
  },
  provider: (id: number) =>
    apiFetch<ServiceProviderDetail>(`/admin/services/providers/${id}/`),
  createProvider: (body: {
    name: string;
    kind: ProviderKind;
    website?: string;
    categories?: string[];
    aliases?: ServiceAlias[];
  }) =>
    apiFetch<ServiceProviderDetail>("/admin/services/providers/", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateProvider: (id: number, body: Record<string, unknown>) =>
    apiFetch<ServiceProviderDetail>(`/admin/services/providers/${id}/`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteProvider: (id: number) =>
    apiFetch<void>(`/admin/services/providers/${id}/`, { method: "DELETE" }),
  extract: (id: number) =>
    apiFetch<{ queued: string }>(`/admin/services/providers/${id}/extract/`, {
      method: "POST",
    }),
  runs: () =>
    apiFetch<{ results: OnboardingRun[] }>("/admin/services/onboard/"),
  onboard: (body: { urls: string; kind: string; publish: boolean }) =>
    apiFetch<{ results: OnboardingRun[] }>("/admin/services/onboard/", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  mentions: (
    params: { status?: string; provider?: number; offset?: number } = {},
  ) => {
    const qs = new URLSearchParams();
    if (params.status) qs.set("status", params.status);
    if (params.provider) qs.set("provider", String(params.provider));
    if (params.offset) qs.set("offset", String(params.offset));
    return apiFetch<{
      results: ServiceMentionRow[];
      total: number;
      offset: number;
    }>(`/admin/services/mentions/?${qs.toString()}`);
  },
  review: (ids: number[], status: "confirmed" | "rejected" | "pending") =>
    apiFetch<{ updated: number }>("/admin/services/mentions/review/", {
      method: "POST",
      body: JSON.stringify({ ids, status }),
    }),
  categories: () =>
    apiFetch<{ results: ServiceCategoryNode[] }>("/admin/services/categories/"),
  reviewQueue: () => apiFetch<ReviewQueue>("/admin/services/review/"),
  trust: (id: number, trusted: boolean) =>
    apiFetch<{ trusted: boolean; confirmed: number }>(
      `/admin/services/providers/${id}/trust/`,
      { method: "POST", body: JSON.stringify({ trusted }) },
    ),
  crawlReleases: (id: number) =>
    apiFetch<{ queued: string }>(`/admin/services/providers/${id}/releases/`, {
      method: "POST",
    }),
  claims: (status = "open") =>
    apiFetch<{ results: ServiceClaimRow[]; counts: Record<string, number> }>(
      `/admin/services/claims/?status=${encodeURIComponent(status)}`,
    ),
  decideClaim: (id: number, action: "approve" | "reject", notes = "") =>
    apiFetch<ServiceClaimRow>(`/admin/services/claims/${id}/`, {
      method: "POST",
      body: JSON.stringify({ action, notes }),
    }),
};

export interface ServiceClaimRow {
  id: number;
  intent: "claim" | "remove";
  intent_label: string;
  status: string;
  status_label: string;
  provider: {
    id: number;
    name: string;
    path: string;
    domain: string | null;
    status: string;
    members: number;
  };
  user: { id: number; email: string; name: string };
  work_email: string;
  email_domain: string;
  domain_matches: boolean;
  job_title: string;
  message: string;
  email_verified_at: string | null;
  review_notes: string;
  reviewed_at: string | null;
  created_at: string;
}
