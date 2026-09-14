/**
 * The `[id]` route params for every company, for `generateStaticParams`.
 *
 * Shared by the profile page and its `/news` sub-page. A page's
 * generateStaticParams does not reach sibling routes, and both routes set
 * `dynamicParams = false`, so each has to produce the same list or one of
 * them 404s for companies the other serves.
 */
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export type CompanyParamRecord = {
  id: number;
  name?: string | null;
  slug?: string | null;
  news_count?: number | null;
};

export async function fetchAllCompanyParams(): Promise<CompanyParamRecord[]> {
  const out: CompanyParamRecord[] = [];
  let page = 1;
  let hasMore = true;

  while (hasMore) {
    const res = await fetch(
      `${API_BASE_URL}/companies/?page=${page}&page_size=100`,
    );
    if (!res.ok) break;
    const data = await res.json();
    const results: CompanyParamRecord[] = data.results || [];
    // Every real company is prerendered, not just the ones thick enough to
    // index. With dynamicParams disabled, anything left out of this list
    // 404s -- and a thin-but-real company should still have a page. Whether
    // it is indexed is decided per page, separately.
    out.push(...results.filter((c) => c.name));
    hasMore = !!data.next;
    page++;
  }

  return out;
}

export function companyParam(company: CompanyParamRecord): { id: string } {
  return { id: company.slug ? `${company.id}-${company.slug}` : String(company.id) };
}

export async function companyStaticParams(): Promise<{ id: string }[]> {
  try {
    return (await fetchAllCompanyParams()).map(companyParam);
  } catch {
    return [];
  }
}
