import { notFound } from "next/navigation";
import CompanyDetailClient from "../CompanyDetailClient";
import RouteScrollTarget from "@/components/RouteScrollTarget";
import CompanyProfileContent, {
  type ResourceRow,
} from "../CompanyProfileContent";
import type { NewsRelease, Project } from "@/lib/api";
import { parseCompanyIdParam } from "@/lib/companyUrl";
import { companyStaticParams } from "@/lib/companyStaticParams";
import {
  dedupeReleases,
  PROFILE_NEWS_RELEASE_FIELDS,
} from "@/lib/newsReleases";
import { fetchWithRetry } from "@/lib/newsFeed";
import { relatedCompanies } from "@/lib/relatedCompanies";
import {
  fetchCompanyReports,
  fetchDrillResults,
  fetchSimilarCompanies,
} from "@/lib/companyExtrasApi";
import { fetchPublicAnswers } from "@/lib/publicAnswers";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

type Props = {
  params: Promise<{ id: string }>;
};

export async function generateStaticParams() {
  return companyStaticParams();
}

// Ids outside generateStaticParams render on demand and are then cached like
// the prerendered ones. This used to be `false`: with dynamic params enabled
// Next serves an ISR shell for an unknown id and answers HTTP 200, so
// /companies/<anything> read as a soft 404 over an unbounded URL space. But
// `false` also 404'd every company onboarded after the last build until the
// next deploy (NevGold, 2026-10-24). The soft-404 guard now lives in
// proxy.ts, which asks the API before the route runs and answers a real 404
// for an id that does not exist; only an existing company reaches this page.
export const dynamicParams = true;

export const revalidate = 3600;

export default async function CompanyDetailPage({ params }: Props) {
  const { id: rawSegment } = await params;
  const numericId = parseCompanyIdParam(rawSegment);
  if (numericId === null) notFound();

  // Each fetch retries once after a pause (lib/newsFeed.ts): the API drops
  // the odd connection while a build prerenders 640 pages. A dropped
  // connection used to become notFound() here, a real 404 for a real
  // company, served until the next build; Google reported three of them
  // from the sitemap on 2026-09-16. Now a failure throws in every phase:
  // at request time ISR keeps the last good render, and during a build the
  // build fails and deploy.sh keeps the previous one. A failed deploy is
  // recoverable; a 404 on a listed company is not, until someone notices.
  // Only an API 404 means the company is gone.
  const opts = { next: { revalidate: 3600 } };
  const [
    companyRes,
    projectsRes,
    newsRes,
    resourcesRes,
    insiderRes,
    reports,
    similar,
    drillResults,
  ] = await Promise.all([
    fetchWithRetry(`${API_BASE_URL}/companies/${numericId}/`, opts),
    fetchWithRetry(`${API_BASE_URL}/companies/${numericId}/projects/`, opts),
    // `fields=` drops `full_text` (3.3 MB for one company, over Next's
    // 2 MB fetch-cache ceiling); see the note in (profile)/layout.tsx.
    fetchWithRetry(
      `${API_BASE_URL}/companies/${numericId}/news-releases/?fields=${PROFILE_NEWS_RELEASE_FIELDS}`,
      opts,
    ),
    fetchWithRetry(
      `${API_BASE_URL}/resources/?company=${numericId}&page_size=200`,
      opts,
    ),
    // Anonymous, so the tier gate leaves the 30-day counts: enough for a key
    // fact. Optional, so no retry: a failure must not hold the page for the
    // retry pause the other four are allowed.
    fetch(
      `${API_BASE_URL}/companies/${numericId}/insider-activity/?summary=1`,
      opts,
    ).catch(() => null),
    // Reports on file and similar companies: optional the same way, an
    // empty list on any failure (lib/companyExtrasApi.ts).
    fetchCompanyReports(numericId),
    fetchSimilarCompanies(numericId),
    // Drill results on file: optional the same way, null on any failure.
    fetchDrillResults(numericId),
  ]);
  // Published Socrates answers about the company, for the Overview tab:
  // optional (an empty list on any failure) and refreshed in the browser,
  // so the page's hour of caching never keeps an answer taken down.
  const answers = await fetchPublicAnswers(numericId, 3600);

  if (!companyRes) {
    throw new Error(
      `company ${numericId}: API unreachable after retry; not rendering a 404 for a real company`,
    );
  }
  if (companyRes.status === 404) notFound();
  if (!companyRes.ok) {
    throw new Error(
      `company ${numericId}: API returned ${companyRes.status}; not rendering a 404 for a real company`,
    );
  }

  const company = await companyRes.json();
  let insiderSummary: {
    buys: number;
    sells: number;
    latest: string | null;
  } | null = null;
  let hasInsiderFilings = false;
  try {
    if (insiderRes?.ok) {
      const ins = await insiderRes.json();
      hasInsiderFilings = (ins?.total_filings ?? 0) > 0;
      const w30 = ins?.summary?.windows?.["30"];
      if (w30 && (ins.total_filings ?? 0) > 0) {
        insiderSummary = {
          buys: w30.buys?.count ?? 0,
          sells: w30.sells?.count ?? 0,
          latest: ins.summary?.latest_transaction_date ?? null,
        };
      }
    }
  } catch {
    insiderSummary = null;
  }
  const projects = projectsRes?.ok ? await projectsRes.json() : [];
  const projectList: Project[] = Array.isArray(projects)
    ? projects
    : projects.results || [];

  // The news endpoint returns a `financial` bucket that is a SUBSET of
  // `non_financial` (which is really "all releases"), so a naive merge lists
  // every financing release twice. Dedupe by id.
  let news: NewsRelease[] = [];
  if (newsRes?.ok) {
    try {
      const payload = await newsRes.json();
      const merged = Array.isArray(payload)
        ? payload
        : [...(payload.financial || []), ...(payload.non_financial || [])];
      news = dedupeReleases(merged);
    } catch {
      news = [];
    }
  }

  // Resource estimates across the company's projects. Empty for the ~75%
  // of companies without one on file; the section simply does not render.
  let resources: ResourceRow[] = [];
  if (resourcesRes?.ok) {
    try {
      const payload = await resourcesRes.json();
      resources = Array.isArray(payload) ? payload : payload.results || [];
    } catch {
      resources = [];
    }
  }

  // Same-commodity neighbours (lib/relatedCompanies.ts). Cached like the
  // other fetches; a failure yields an empty list, never a broken page.
  const related = await relatedCompanies({
    ...company,
    id: numericId,
    projects: projectList,
  });

  // BreadcrumbList + NewsArticle JSON-LD are emitted from the (profile)
  // route-group layout — see comment there for the Next.js 16 RSC caveat.

  return (
    <>
      <RouteScrollTarget />
      <CompanyDetailClient
        initialCompany={company}
        initialProjects={projectList}
        reportCount={reports.length}
        initialAnswers={answers}
      />
      {/*
        Server-rendered facts below the interactive tabs. The tabs are a client
        component, so until now every profile shipped roughly 250 crawlable
        words no matter how much data sat behind it.
      */}
      <CompanyProfileContent
        company={company}
        projects={projectList}
        news={news}
        resources={resources}
        related={related}
        insiderSummary={insiderSummary}
        hasInsiderFilings={hasInsiderFilings}
        reports={reports}
        similar={similar}
        drillResults={drillResults}
      />
    </>
  );
}
