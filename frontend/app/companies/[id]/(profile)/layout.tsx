import { companyHref, parseCompanyIdParam } from "@/lib/companyUrl";
import { dedupeReleases } from "@/lib/newsReleases";
import type { Company, NewsRelease } from "@/lib/api";
import { jsonLd } from "@/lib/jsonLd";

/**
 * JSON-LD that is true of the profile page only.
 *
 * The parent `[id]/layout.tsx` wraps every sub-route (/news, /financing,
 * /events) and used to emit these blocks on all of them — so /news carried
 * a breadcrumb ending at the profile and ten NewsArticle entries whose
 * mainEntityOfPage was the profile URL. This route group scopes them to
 * `/companies/{id}-{slug}` itself; /news emits its own breadcrumb.
 *
 * Still a layout rather than the page: in Next.js 16, sibling <script> nodes
 * inside a page's Fragment-return alongside a Client Component get streamed
 * into RSC chunks instead of being emitted as DOM elements.
 */

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Same list in page.tsx, so both fetches ask for the same URL.
const NEWS_RELEASE_FIELDS =
  "id,title,release_date,release_type,url,summary,updated_at";

type Props = {
  params: Promise<{ id: string }>;
  children: React.ReactNode;
};

export default async function CompanyProfileLayout({
  children,
  params,
}: Props) {
  const { id: rawSegment } = await params;
  const numericId = parseCompanyIdParam(rawSegment);
  if (numericId === null) return <>{children}</>;

  let company: Company | null = null;
  let newsReleases: NewsRelease[] = [];
  try {
    const [cRes, nRes] = await Promise.all([
      fetch(`${API_BASE_URL}/companies/${numericId}/`, {
        next: { revalidate: 3600 },
      }),
      // `fields=`: the `financial` bucket's serializer carries `full_text`,
      // which put one company's payload at 3.3 MB -- over the 2 MB Next will
      // cache for a fetch, so the page re-fetched it on every revalidation.
      // These are the keys the JSON-LD below and the profile page read.
      fetch(
        `${API_BASE_URL}/companies/${numericId}/news-releases/?fields=${NEWS_RELEASE_FIELDS}`,
        { next: { revalidate: 1800 } },
      ),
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

  const newsArticleJsonLd = newsReleases.slice(0, 10).map((nr) => ({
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
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      {newsArticleJsonLd.map((article, i) => (
        <script
          key={i}
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: jsonLd(article) }}
        />
      ))}
      {children}
    </>
  );
}
