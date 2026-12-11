import CompaniesClient from "./CompaniesClient";
import CompanyDirectoryIndex from "./CompanyDirectoryIndex";
import RouteScrollTarget from "@/components/RouteScrollTarget";
import { fetchSignupOffer } from "@/lib/signupOffer";
import type { Company } from "@/lib/api";
import { jsonLd } from "@/lib/jsonLd";

// Home > Companies, for the directory page only (see layout.tsx).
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
  ],
};

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export default async function CompaniesPage() {
  // null, not [], when the API did not answer: the client then fetches on
  // mount instead of rendering (and ISR caching for an hour) an empty
  // directory. [] is reserved for a genuine empty result.
  let initialCompanies: Company[] | null = null;
  let initialTotalCount = 0;

  try {
    const res = await fetch(`${API_BASE_URL}/companies/?page=1&page_size=9`, {
      next: { revalidate: 3600 },
    });
    if (res.ok) {
      const data = await res.json();
      initialCompanies = data.results || [];
      initialTotalCount = data.count || 0;
    }
  } catch {
    // Fall back to client-side fetch
  }

  // Read server-side so the CTA copy is correct in the first paint. Paid search
  // traffic should never see the wrong offer flash and then change.
  const signupOffer = await fetchSignupOffer();

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      <RouteScrollTarget />
      <CompaniesClient
        initialCompanies={initialCompanies}
        initialTotalCount={initialTotalCount}
        signupOffer={signupOffer}
      />
      {/*
        The grid above server-renders nine companies and paginates in client
        state, so the HTML carried nine profile links and no page= links.
        This is what actually makes 385 profiles reachable by internal link
        rather than by sitemap alone.
      */}
      <CompanyDirectoryIndex />
    </>
  );
}
