/**
 * Company profile extras (backend: core/views/company_extras.py): technical
 * reports on file, MD&A excerpts, similar companies, and the data behind
 * the project pages.
 *
 * In the browser the MD&A excerpts load through useCompanyTab (apiFetch with
 * the signed-in token, so the gate applies and a sign-in refetches). The
 * server-side fetchers below use plain fetch with an ISR revalidate: apiFetch
 * sends `cache: "no-store"`, which in a server component opts the whole
 * route out of static rendering.
 */

import { companyHref } from "@/lib/companyUrl";

const SERVER_API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export interface CompanyReport {
  id: number;
  title: string;
  document_type: string;
  document_type_label: string;
  document_date: string | null;
  url: string;
  project: { id: number; name: string } | null;
}

/** One row of "Drill results on file" (backend: core/drill_results.py). Every
 *  word is the API's; the page only draws it. */
export interface DrillResultRow {
  release_id: number;
  date: string;
  date_text: string;
  title: string;
  url: string;
  interval: string;
}

export interface DrillResults {
  company_id: number;
  heading: string;
  rows: DrillResultRow[];
  total: number;
  lead?: string;
  note?: string;
  guide?: { before: string; text: string; href: string; after: string };
}

export interface SimilarCompany {
  id: number;
  name: string;
  slug: string | null;
  ticker: string;
  exchange: string;
  /** The flagship project's commodity key ("gold", "rare_earths"), or "". */
  commodity: string;
}

export interface MdaDocument {
  /** The processed Document's id. */
  id: number;
  title: string;
  period_end: string | null;
  period_label: string;
  source_url: string;
}

export interface MdaSection {
  section_type: string;
  /** Reads inside a sentence once its first letter is lowered. */
  label: string;
  heading: string;
  /** Null below Prospector. */
  text: string | null;
  truncated: boolean;
  document: MdaDocument;
}

export interface CompanyMda {
  document: MdaDocument | null;
  sections: MdaSection[];
  is_locked: boolean;
}

export interface ProjectRelease {
  id: number;
  title: string;
  release_date: string | null;
  release_type: string;
  url: string;
  summary: string;
}

export interface ProjectDocument {
  id: number;
  title: string;
  document_type: string;
  document_type_label: string;
  document_date: string | null;
  url: string;
  processed: boolean;
}

export interface ProjectDisclosures {
  project: { id: number; name: string };
  release_count: number;
  releases: ProjectRelease[];
  document_count: number;
  documents: ProjectDocument[];
}

/** One row of the project-pages sitemap feed. */
export interface ProjectPageRow {
  id: number;
  name: string;
  company_id: number;
  company_slug: string | null;
  company_name: string;
  resources: number;
  studies: number;
  releases: number;
  documents: number;
  lastmod: string | null;
}

export const companyExtrasPaths = {
  reports: (companyId: number | string) => `/companies/${companyId}/reports/`,
  mda: (companyId: number | string) => `/companies/${companyId}/mda/`,
  similar: (companyId: number | string) => `/companies/${companyId}/similar/`,
  drillResults: (companyId: number | string) =>
    `/companies/${companyId}/drill-results/`,
  projectDisclosures: (
    companyId: number | string,
    projectId: number | string,
  ) => `/companies/${companyId}/projects/${projectId}/disclosures/`,
  projectPages: () => `/project-pages/`,
};

/** `/companies/{id}-{slug}/projects/{projectId}` */
export function projectHref(
  company: { id: number | string; slug?: string | null },
  projectId: number | string,
): string {
  return `${companyHref(company)}/projects/${projectId}`;
}

/**
 * Whether a project page is worth a search result: a reported resource, an
 * economic study, a document filed under it, or at least
 * MIN_INDEXABLE_PROJECT_RELEASES releases. A page with a name, a country and
 * a release or two is a stub. The page's robots rule and the sitemap both
 * read this, so nothing is submitted and then noindexed.
 */
export const MIN_INDEXABLE_PROJECT_RELEASES = 3;

export function projectPageIndexable(counts: {
  resources: number;
  studies: number;
  releases: number;
  documents: number;
}): boolean {
  return (
    counts.resources > 0 ||
    counts.studies > 0 ||
    counts.documents > 0 ||
    counts.releases >= MIN_INDEXABLE_PROJECT_RELEASES
  );
}

// ---------------------------------------------------------------------------
// Server-side fetchers (server components, sitemap)
// ---------------------------------------------------------------------------

async function serverJson<T>(path: string, revalidate: number): Promise<T> {
  const res = await fetch(`${SERVER_API_BASE_URL}${path}`, {
    next: { revalidate },
  });
  if (!res.ok) throw new Error(`${path}: API returned ${res.status}`);
  return res.json() as Promise<T>;
}

/** Optional on the profile: a failure is an empty list, never a broken page. */
export async function fetchCompanyReports(
  companyId: number,
): Promise<CompanyReport[]> {
  try {
    const rows = await serverJson<CompanyReport[]>(
      companyExtrasPaths.reports(companyId),
      3600,
    );
    return Array.isArray(rows) ? rows : [];
  } catch {
    return [];
  }
}

/** Optional on the profile, like the reports: null on any failure, and the
 *  section is not drawn. The API caches it per Toronto day. */
export async function fetchDrillResults(
  companyId: number,
): Promise<DrillResults | null> {
  try {
    const data = await serverJson<DrillResults>(
      companyExtrasPaths.drillResults(companyId),
      3600,
    );
    return data && Array.isArray(data.rows) ? data : null;
  } catch {
    return null;
  }
}

/** Optional on the profile, like the reports. The API caches it a day. */
export async function fetchSimilarCompanies(
  companyId: number,
): Promise<SimilarCompany[]> {
  try {
    const rows = await serverJson<SimilarCompany[]>(
      companyExtrasPaths.similar(companyId),
      3600,
    );
    return Array.isArray(rows) ? rows : [];
  } catch {
    return [];
  }
}

/** Every listed company's active projects with their content counts. Throws
 *  on failure; the sitemap decides what a failure means there. */
export async function fetchProjectPages(
  revalidate: number,
): Promise<ProjectPageRow[]> {
  const data = await serverJson<{ projects?: ProjectPageRow[] }>(
    companyExtrasPaths.projectPages(),
    revalidate,
  );
  return Array.isArray(data.projects) ? data.projects : [];
}
