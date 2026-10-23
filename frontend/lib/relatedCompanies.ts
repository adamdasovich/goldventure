/**
 * "More {commodity} companies" links for a company profile.
 *
 * Before this, a profile linked to the directory, two tools, two guides and
 * the company's own website — and to no other company. PageRank entered
 * 390 profiles and stopped there, which is what "discovered / crawled –
 * currently not indexed" looked like in Search Console.
 *
 * Selection is a ring, not a ranking: the same-commodity companies are sorted
 * by name and each profile links to its three neighbours on either side. A
 * "top six by market cap" list would hand every inbound link to the same six
 * companies; the ring gives every company roughly six inbound links from its
 * peers, and the set is deterministic so the links do not churn between
 * revalidations.
 */

import { primaryCommodity, type SeoCompany } from "@/lib/companySeo";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export type RelatedCompany = {
  id: number;
  name: string;
  slug?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
};

export type RelatedCompanies = {
  /** Lower-case commodity the ring was built on, or "" for the all-company ring. */
  commodity: string;
  companies: RelatedCompany[];
};

const RING_EACH_SIDE = 3;

async function fetchCompanies(query: string): Promise<RelatedCompany[]> {
  try {
    const res = await fetch(`${API_BASE_URL}/companies/?${query}`, {
      next: { revalidate: 3600 },
    });
    if (!res.ok) return [];
    const data = await res.json();
    const rows: Partial<RelatedCompany>[] = Array.isArray(data)
      ? data
      : data.results || [];
    return rows
      .filter((c): c is RelatedCompany => !!(c && c.id && c.name))
      .map((c) => ({
        id: c.id,
        name: c.name,
        slug: c.slug,
        ticker_symbol: c.ticker_symbol,
        exchange: c.exchange,
      }));
  } catch {
    return [];
  }
}

/** Neighbours of `selfId` in the name-sorted ring, `each` on either side. */
export function ringNeighbours(
  companies: RelatedCompany[],
  selfId: number,
  each: number = RING_EACH_SIDE,
): RelatedCompany[] {
  const sorted = companies
    .filter((c, i, arr) => arr.findIndex((o) => o.id === c.id) === i)
    .sort((a, b) => a.name.localeCompare(b.name, "en") || a.id - b.id);
  const n = sorted.length;
  if (n <= 1) return [];
  const self = sorted.findIndex((c) => c.id === selfId);
  const others = self === -1 ? n : n - 1;
  const take = Math.min(each, Math.floor(others / 2));
  // Only tiny sets need the odd leftover; big rings stay at exactly 2*each.
  const extra = take < each && others - take * 2 > 0 ? 1 : 0;
  const start = self === -1 ? 0 : self;
  const out: RelatedCompany[] = [];
  for (let k = take; k >= 1; k--) out.push(sorted[(start - k + n) % n]);
  for (let k = 1; k <= take + extra; k++) out.push(sorted[(start + k) % n]);
  return out.filter((c) => c.id !== selfId);
}

export async function relatedCompanies(
  company: SeoCompany & { id: number },
): Promise<RelatedCompanies> {
  const commodity = primaryCommodity(company);
  if (commodity) {
    const peers = await fetchCompanies(
      `commodity=${encodeURIComponent(commodity)}&page_size=500`,
    );
    const ring = ringNeighbours(peers, company.id);
    if (ring.length) return { commodity, companies: ring };
  }
  const all = await fetchCompanies("page_size=500");
  return { commodity: "", companies: ringNeighbours(all, company.id) };
}
