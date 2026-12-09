/**
 * Fetches shared by the project page, its metadata and its layout. Next
 * memoises identical fetch() calls within one render, so the three ask the
 * API once.
 *
 * Same failure rule as the profile: null only when the API says 404; a
 * dropped connection or a 5xx throws, so ISR keeps the last good render
 * instead of caching a 404 for a real project.
 */

import { fetchWithRetry } from "@/lib/newsFeed";
import {
  companyExtrasPaths,
  type ProjectDisclosures,
} from "@/lib/companyExtrasApi";
import type { ResourceRow } from "../../CompanyProfileContent";

export const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const BASE = "https://juniorminingintelligence.com";

const OPTS = { next: { revalidate: 3600 } };

export type ProjectCompany = {
  id: number;
  name: string;
  slug?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
  status?: string | null;
  website?: string | null;
  logo_url?: string | null;
};

export type EconomicStudyRow = {
  id: number;
  study_type: string;
  release_date: string | null;
  // The currency of npv_5_usd and initial_capex_usd as the report states
  // them: "CAD", "USD", or "" when not recorded (read as US$). 2026-11-29.
  currency?: string | null;
  npv_5_usd?: string | number | null;
  irr_percent?: string | number | null;
  payback_years?: string | number | null;
  annual_production_oz?: number | null;
  mine_life_years?: string | number | null;
  aisc_per_oz?: string | number | null;
  initial_capex_usd?: string | number | null;
  gold_price_assumption?: string | number | null;
  report_url?: string | null;
};

export type ProjectDetail = {
  id: number;
  /** ProjectDetailSerializer nests the company (CompanySerializer). */
  company: { id: number } | number;
  name: string;
  project_stage?: string | null;
  primary_commodity?: string | null;
  country?: string | null;
  province_state?: string | null;
  latitude?: string | number | null;
  longitude?: string | number | null;
  description?: string | null;
  ownership_percentage?: string | number | null;
  acquisition_date?: string | null;
  last_drill_program?: string | null;
  is_flagship?: boolean;
  /** The stored province is named in a sentence naming the project
   *  (backend core/project_locations.py). Titles name it only then. */
  location_verified?: boolean;
  resources?: ResourceRow[];
  economic_studies?: EconomicStudyRow[];
};

export type SiblingProject = {
  id: number;
  name: string;
  primary_commodity?: string | null;
  country?: string | null;
  is_flagship?: boolean;
};

/** The project segment is the bare numeric id. */
export function parseProjectIdParam(segment: string): number | null {
  if (!/^\d+$/.test(segment)) return null;
  const n = parseInt(segment, 10);
  return Number.isFinite(n) ? n : null;
}

export function projectCompanyId(project: ProjectDetail): number {
  return typeof project.company === "number"
    ? project.company
    : project.company.id;
}

async function fetchOr404<T>(url: string, what: string): Promise<T | null> {
  const res = await fetchWithRetry(url, OPTS);
  if (!res) throw new Error(`${what}: API unreachable after retry`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${what}: API returned ${res.status}`);
  return res.json() as Promise<T>;
}

export function fetchCompany(id: number) {
  return fetchOr404<ProjectCompany>(
    `${API_BASE_URL}/companies/${id}/`,
    `company ${id}`,
  );
}

export function fetchProject(projectId: number) {
  return fetchOr404<ProjectDetail>(
    `${API_BASE_URL}/projects/${projectId}/`,
    `project ${projectId}`,
  );
}

/** 404 here also means the project is not this company's. */
export function fetchDisclosures(companyId: number, projectId: number) {
  return fetchOr404<ProjectDisclosures>(
    `${API_BASE_URL}${companyExtrasPaths.projectDisclosures(companyId, projectId)}`,
    `project ${projectId} disclosures`,
  );
}

/** The company's other projects, for links; optional, so [] on failure. */
export type NearbyProject = {
  id: number;
  name: string;
  project_stage: string | null;
  has_resources: boolean;
  company: {
    id: number;
    name: string;
    slug: string | null;
    ticker: string | null;
    exchange: string | null;
  };
};

/** Other companies' projects of the same metal in the same verified
 *  province (`projects/<id>/nearby/`); [] on any failure. */
export async function fetchNearbyProjects(
  projectId: number,
): Promise<NearbyProject[]> {
  try {
    const res = await fetch(
      `${API_BASE_URL}/projects/${projectId}/nearby/`,
      OPTS,
    );
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data?.nearby) ? data.nearby : [];
  } catch {
    return [];
  }
}

export async function fetchSiblingProjects(
  companyId: number,
): Promise<SiblingProject[]> {
  try {
    const res = await fetch(
      `${API_BASE_URL}/companies/${companyId}/projects/`,
      OPTS,
    );
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data) ? data : data.results || [];
  } catch {
    return [];
  }
}
