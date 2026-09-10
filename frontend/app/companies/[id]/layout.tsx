import type { Metadata } from "next";
import { companyHref, parseCompanyIdParam } from "@/lib/companyUrl";
import { dedupeReleases } from "@/lib/newsReleases";
import {
  companyDescription,
  companyTitle,
  displayTicker,
  exchangeLabel,
} from "@/lib/companySeo";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

type Props = {
  params: Promise<{ id: string }>;
  children: React.ReactNode;
};

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { id: rawSegment } = await params;
  const numericId = parseCompanyIdParam(rawSegment);

  if (numericId === null) {
    // A segment with no numeric id is not a company page and must not
    // canonicalise to itself; point it at the directory and keep it out.
    return {
      title: "Company Not Found",
      robots: { index: false, follow: true },
      alternates: {
        canonical: "https://juniorminingintelligence.com/companies",
      },
    };
  }

  try {
    const response = await fetch(`${API_BASE_URL}/companies/${numericId}/`, {
      next: { revalidate: 3600 },
    });

    if (!response.ok) {
      return {
        title: "Company Not Found",
        alternates: {
          canonical: `https://juniorminingintelligence.com${companyHref({ id: numericId })}`,
        },
      };
    }

    const company = await response.json();
    const canonicalPath = companyHref(company);
    const canonicalUrl = `https://juniorminingintelligence.com${canonicalPath}`;

    // Title/description templates live in lib/companySeo.ts — see the note
    // there on why they lead with "TSXV: GQC" and the words stock/news/projects.
    // `absolute` keeps the root "| Junior Mining Intelligence" template off:
    // the ticker line already spends the width a SERP title gets.
    const title = companyTitle(company);
    const description = companyDescription(company);

    // Thin profiles (no real description or zero projects) read as soft-404s to
    // Google. Keep them reachable for users but out of the index — this is the
    // page-level counterpart to the sitemap inclusion bar.
    //
    // NOTE: the DETAIL endpoint serializes `projects` (an array); only the LIST
    // endpoint carries `project_count`. Reading `project_count` alone here made
    // `isThin` unconditionally true and noindexed every company page on the
    // site — count the array first and keep the scalar as a fallback.
    const projectCount = Array.isArray(company.projects)
      ? company.projects.length
      : (company.project_count ?? 0);
    const isThin = !company.description || projectCount === 0;

    return {
      title: { absolute: title },
      description,
      ...(isThin && { robots: { index: false, follow: true } }),
      openGraph: {
        title,
        description,
        type: "website",
        url: canonicalUrl,
        siteName: "Junior Mining Intelligence",
        images: [
          {
            url: `/og/company/${rawSegment}`,
            width: 1200,
            height: 630,
            alt: `${company.name} Company Profile`,
          },
        ],
      },
      twitter: {
        card: "summary_large_image",
        title,
        description,
        images: [`/og/company/${rawSegment}`],
      },
      alternates: {
        canonical: canonicalUrl,
      },
    };
  } catch (error) {
    console.error("Error generating metadata:", error);
    return {
      title: "Company Profile",
      alternates: {
        canonical: `https://juniorminingintelligence.com${companyHref({ id: numericId })}`,
      },
    };
  }
}

// Emit BreadcrumbList + NewsArticle JSON-LD from the layout (not the page) —
// in Next.js 16, sibling <script> nodes inside a page's Fragment-return alongside
// a Client Component get streamed into RSC chunks instead of being emitted as
// DOM elements. Layout-level <script> tags render reliably.
export default async function CompanyLayout({ children, params }: Props) {
  const { id: rawSegment } = await params;
  const numericId = parseCompanyIdParam(rawSegment);
  if (numericId === null) return <>{children}</>;

  let company: any = null;
  let newsReleases: any[] = [];
  try {
    const [cRes, nRes] = await Promise.all([
      fetch(`${API_BASE_URL}/companies/${numericId}/`, {
        next: { revalidate: 3600 },
      }),
      fetch(`${API_BASE_URL}/companies/${numericId}/news-releases/`, {
        next: { revalidate: 1800 },
      }),
    ]);
    if (cRes.ok) company = await cRes.json();
    if (nRes.ok) {
      const np = await nRes.json().catch(() => null);
      // `financial` is a subset of `non_financial`, so this concatenation
      // repeats every financing release — dedupe before emitting JSON-LD.
      newsReleases = dedupeReleases(
        Array.isArray(np)
          ? np
          : [
              ...(np?.financial || []),
              ...(np?.non_financial || []),
              ...(np?.results || []),
              ...(np?.news_releases || []),
            ],
      );
      newsReleases.sort(
        (a, b) =>
          new Date(b.release_date || 0).getTime() -
          new Date(a.release_date || 0).getTime(),
      );
    }
  } catch {
    return <>{children}</>;
  }

  if (!company) return <>{children}</>;

  const canonicalUrl = `https://juniorminingintelligence.com${companyHref(company)}`;

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      {
        "@type": "ListItem",
        position: 1,
        name: "Home",
        item: "https://juniorminingintelligence.com",
      },
      {
        "@type": "ListItem",
        position: 2,
        name: "Companies",
        item: "https://juniorminingintelligence.com/companies",
      },
      {
        "@type": "ListItem",
        position: 3,
        name: company.name,
        item: canonicalUrl,
      },
    ],
  };

  // The one Corporation entity for this page. The client component used to
  // emit two of its own (one of them on the bare-id URL), so every profile
  // declared three organisations, two of them at a non-canonical address.
  const exchange = exchangeLabel(company.exchange);
  const ticker = displayTicker(company);
  const corporationJsonLd = {
    "@context": "https://schema.org",
    "@type": "Corporation",
    "@id": `${canonicalUrl}#corporation`,
    name: company.name,
    url: canonicalUrl,
    ...(ticker && { tickerSymbol: exchange ? `${exchange}:${ticker}` : ticker }),
    ...(company.description && {
      description: String(company.description).slice(0, 300),
    }),
    ...(company.website && { sameAs: [company.website] }),
    ...(company.logo_url && { logo: company.logo_url }),
    mainEntityOfPage: { "@type": "WebPage", "@id": canonicalUrl },
  };

  const newsArticleJsonLd = newsReleases.slice(0, 10).map((nr: any) => ({
    "@context": "https://schema.org",
    "@type": "NewsArticle",
    headline: nr.title,
    datePublished: nr.release_date,
    dateModified: nr.updated_at || nr.release_date,
    url: nr.url || canonicalUrl,
    publisher: {
      "@type": "Organization",
      name: company.name,
      ...(company.website && { url: company.website }),
    },
    author: { "@type": "Organization", name: company.name },
    ...(nr.summary && { description: nr.summary.slice(0, 280) }),
    mainEntityOfPage: { "@type": "WebPage", "@id": canonicalUrl },
  }));

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(corporationJsonLd) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(breadcrumbJsonLd) }}
      />
      {newsArticleJsonLd.map((article, i) => (
        <script
          key={i}
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(article) }}
        />
      ))}
      {children}
    </>
  );
}
