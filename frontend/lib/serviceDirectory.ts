/**
 * The public service and dealer directory (Phase 2): types, the client API
 * and the server-side fetchers for /services. Backend:
 * backend/core/views/services.py and core/service_directory.py.
 */

import { apiFetch } from "@/lib/api";

/**
 * Published 2026-11-10 after the owner's review. False puts the directory
 * back to unlisted: the pages carry noindex, the sitemap leaves them out,
 * and the company and project panels show only to superusers (the Tools
 * menu link in components/SiteHeader.tsx is separate).
 */
export const DIRECTORY_PUBLIC = true;

const SERVER_API =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export type DirectoryKind = "service" | "dealer";

export interface DirectoryCategory {
  slug: string;
  name: string;
  kind: DirectoryKind;
  description: string;
  firms: number;
  children: { slug: string; name: string; firms: number }[];
}

export interface DirectoryCard {
  id: number;
  name: string;
  path: string;
  kind: DirectoryKind;
  kind_label: string;
  tagline: string;
  website: string | null;
  logo_url: string | null;
  hq: string | null;
  categories: { slug: string; name: string }[];
  commodities: string[];
  serves_worldwide: boolean;
  named_12m: number;
  companies_12m: number;
  roles_12m: Record<string, number>;
  claimed: boolean;
}

export interface DirectoryList {
  total: number;
  page: number;
  pages: number;
  filters: Record<string, string>;
  category: {
    slug: string;
    name: string;
    description: string;
    parent: { slug: string; name: string } | null;
  } | null;
  results: DirectoryCard[];
  categories: DirectoryCategory[];
}

export interface DirectoryMention {
  date: string | null;
  role: string;
  company: string;
  company_path: string;
  project: string | null;
  release: string | null;
  release_url: string | null;
  evidence: string;
  source: string;
}

export interface DirectoryProvider {
  id: number;
  name: string;
  legal_name: string | null;
  path: string;
  kind: DirectoryKind;
  kind_label: string;
  website: string | null;
  domain: string | null;
  logo_url: string | null;
  tagline: string;
  description: string;
  founded_year: number | null;
  employee_band: string | null;
  hq: string | null;
  listed: string | null;
  categories: { slug: string; name: string }[];
  commodities: string[];
  regions: string[];
  serves_worldwide: boolean;
  qp_count: number | null;
  contacts: {
    email: string | null;
    phone: string | null;
    linkedin: string | null;
  };
  offerings: { name: string; description: string }[];
  offices: {
    name: string;
    city: string;
    region: string;
    country: string;
    head_office: boolean;
  }[];
  certifications: {
    standard: string;
    scope: string;
    valid_until: string | null;
    checked: boolean;
  }[];
  mentions: {
    named_12m: number;
    companies_12m: number;
    by_role_12m: Record<string, number>;
    companies: {
      id: number;
      name: string;
      path: string;
      ticker: string | null;
      times: number;
      last: string | null;
    }[];
    recent: DirectoryMention[];
  };
  posts: { title: string; date: string | null; url: string }[];
  posts_stored: number;
  claimed: boolean;
  registration?: string;
  updated_at: string | null;
}

export interface PanelRow {
  provider: { id: number; name: string; path: string; kind: DirectoryKind };
  role: string;
  times: number;
  last: string | null;
  release: string | null;
  release_url: string | null;
}

export interface MyListing {
  id: number;
  name: string;
  path: string;
  status: string;
  kind: DirectoryKind;
  website: string;
  tagline: string;
  description: string;
  hq_city: string;
  hq_region: string;
  hq_country: string;
  phone: string;
  general_email: string;
  linkedin_url: string;
  founded_year: number | null;
  employee_band: string;
  employee_bands: { value: string; label: string }[];
  commodities: string[];
  service_regions: string[];
  serves_worldwide: boolean;
  categories: string[];
  updated_at: string | null;
}

export interface MyListings {
  listings: MyListing[];
  requests: {
    id: number;
    provider: string;
    path: string;
    intent: "claim" | "remove";
    status: string;
    status_label: string;
    created_at: string;
  }[];
  commodity_choices: { value: string; label: string }[];
}

/** "/services/12-als" or "12" -> 12; a category slug -> null. */
export function providerIdFromSlug(slug: string): number | null {
  const m = /^(\d+)(?:-|$)/.exec(slug);
  return m ? Number(m[1]) : null;
}

export function fmtDay(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-CA", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

async function serverGet<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${SERVER_API}${path}`, {
      next: { revalidate: 600 },
    });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

/** Server components: null on a 404 or an unreachable API. */
export const directoryServer = {
  list: (params: Record<string, string | undefined>) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v) qs.set(k, v);
    const s = qs.toString();
    return serverGet<DirectoryList>(`/services/${s ? `?${s}` : ""}`);
  },
  provider: (id: number) => serverGet<DirectoryProvider>(`/services/${id}/`),
  sitemap: () =>
    serverGet<{
      results: { path: string; updated_at: string | null }[];
      categories: string[];
    }>("/services/sitemap/"),
};

export const directoryAPI = {
  companyPanel: (companyId: number) =>
    apiFetch<{ results: PanelRow[] }>(
      `/companies/${companyId}/service-providers/`,
      { anonymous: true },
    ),
  projectPanel: (projectId: number) =>
    apiFetch<{ results: PanelRow[] }>(
      `/projects/${projectId}/service-providers/`,
      { anonymous: true },
    ),
  financingDealers: (financingId: number) =>
    apiFetch<{
      results: { id: number; name: string; path: string; role: string }[];
    }>(`/financings/${financingId}/dealers/`, { anonymous: true }),
  claim: (
    providerId: number,
    body: {
      intent: "claim" | "remove";
      work_email: string;
      job_title: string;
      message?: string;
    },
  ) =>
    apiFetch<{ status: string; work_email: string }>(
      `/services/${providerId}/claim/`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  verify: (token: string) =>
    apiFetch<{
      status: string;
      intent: "claim" | "remove";
      provider: { name: string; path: string };
    }>("/services/claims/verify/", {
      method: "POST",
      body: JSON.stringify({ token }),
      anonymous: true,
    }),
  myListings: () => apiFetch<MyListings>("/account/service-listings/"),
  updateListing: (providerId: number, body: Partial<MyListing>) =>
    apiFetch<MyListing>(`/account/service-listings/${providerId}/`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
};
