import { notFound } from "next/navigation";
import CompanyDetailClient from "../CompanyDetailClient";
import CompanyProfileContent from "../CompanyProfileContent";
import { parseCompanyIdParam } from "@/lib/companyUrl";
import { companyStaticParams } from "@/lib/companyStaticParams";
import { dedupeReleases } from "@/lib/newsReleases";
import { failOrFallback, fetchWithRetry } from "@/lib/newsFeed";
import { relatedCompanies } from "@/lib/relatedCompanies";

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

// Anything outside generateStaticParams 404s at the router instead of being
// rendered. notFound() alone could not do this: with dynamic params enabled
// Next serves an ISR shell for an unknown id and answers HTTP 200, so
// /companies/<anything> read as a soft 404 over an unbounded URL space, and a
// deleted company left a live-looking page behind.
export const dynamicParams = false;

export const revalidate = 3600;

export default async function CompanyDetailPage({ params }: Props) {
  const { id: rawSegment } = await params;
  const numericId = parseCompanyIdParam(rawSegment);
  if (numericId === null) notFound();

  // Each fetch retries once after a pause (lib/newsFeed.ts): the API drops
  // the odd connection while a build prerenders 640 pages against two
  // Gunicorn workers. A dropped connection used to become notFound() here,
  // a 404 for a real company, cached until the next revalidation; Google
  // reported those as soft 404s. Now: at request time throw, so ISR keeps
  // the last good render; only an API 404 means the company is gone.
  const opts = { next: { revalidate: 3600 } };
  const [companyRes, projectsRes, newsRes, resourcesRes] = await Promise.all([
    fetchWithRetry(`${API_BASE_URL}/companies/${numericId}/`, opts),
    fetchWithRetry(`${API_BASE_URL}/companies/${numericId}/projects/`, opts),
    fetchWithRetry(`${API_BASE_URL}/companies/${numericId}/news-releases/`, opts),
    fetchWithRetry(`${API_BASE_URL}/resources/?company=${numericId}&page_size=200`, opts),
  ]);

  if (!companyRes) {
    failOrFallback("company API unreachable; keeping the last good render");
    notFound();
  }
  if (companyRes.status === 404) notFound();
  if (!companyRes.ok) {
    failOrFallback(`company API returned ${companyRes.status}; keeping the last good render`);
    notFound();
  }

  const company = await companyRes.json();
  const projects = projectsRes?.ok ? await projectsRes.json() : [];
  const projectList: any[] = Array.isArray(projects)
    ? projects
    : projects.results || [];

  // The news endpoint returns a `financial` bucket that is a SUBSET of
  // `non_financial` (which is really "all releases"), so a naive merge lists
  // every financing release twice. Dedupe by id.
  let news: any[] = [];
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
  let resources: any[] = [];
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
      <CompanyDetailClient
        initialCompany={company}
        initialProjects={projectList}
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
      />
    </>
  );
}
