/**
 * The cross-company press-release feed behind /news and /news/{commodity}.
 *
 * One endpoint, `/news/releases/?days=N`, returns every release in the
 * window with the issuing company and the commodities of its active
 * projects. The commodity pages and the sitemap cut that one payload by
 * facet here rather than asking the API once per commodity.
 *
 * Windows (measured 2026-09-14): 7 days held 168 releases from 129
 * companies, enough for /news. Per commodity, 7 days was too thin for
 * everything but gold and copper, so the commodity pages read 30 days
 * (gold 444, copper 108, silver 81, nickel/lithium/uranium ~20). Cobalt,
 * rare earths and graphite stay under ten even at 30 days and are
 * noindexed by the bar below.
 */
import type { AssayBand } from "@/lib/adjectiveAssay";
import type { FacetConfig } from "@/lib/commodityFacets";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/** /news window. */
export const FEED_DAYS = 7;
/** /news/{commodity} window. */
export const COMMODITY_FEED_DAYS = 30;
/** Most rows a commodity page renders. Gold held 444 in a 30-day window on
 *  2026-09-14 and the page weighed 1.1MB: each row is emitted twice, once as
 *  HTML and once in the inline RSC payload. The newest 200 keeps it near
 *  the copper page's size; the count still states the full window. */
export const MAX_COMMODITY_ROWS = 200;
/** Fewer releases than this in its window and a commodity page is noindexed
 *  and left out of the sitemap. Both read this one constant. */
export const MIN_INDEXABLE_COMMODITY_NEWS = 10;

export type FeedCompany = {
  id: number;
  name: string;
  slug?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
  status?: string | null;
};

export type FeedRelease = {
  id: number;
  title: string;
  release_date: string | null;
  release_type: string;
  url: string;
  is_material: boolean;
  /** AI summary (core/news_summaries.py) when written, else "". */
  summary?: string;
  excerpt: string;
  /** The Adjective Assay's band (lib/adjectiveAssay.ts), or null. */
  assay?: AssayBand | null;
  company: FeedCompany;
  commodities: string[];
};

export type ReleaseFeed = {
  days: number;
  since: string;
  until: string;
  count: number;
  company_count: number;
  releases: FeedRelease[];
};

/**
 * What a page should do when its data fetch fails.
 *
 * At request time (ISR revalidation) throw: Next then keeps serving the
 * last good render instead of caching an empty page for the whole window,
 * which is what happened on 2026-09-14 while the API was down. During
 * `next build` there is no last good render to keep, and one dropped
 * connection across 642 prerenders would fail the whole deploy, so the
 * page falls back to its empty state instead.
 */
export function failOrFallback(message: string): void {
  if (process.env.NEXT_PHASE === "phase-production-build") return;
  throw new Error(message);
}

/** Two retries, 2s then 5s: the failures seen are dropped connections while
 *  gunicorn recycles a worker (`--max-requests 5000`; a build's ~5k calls
 *  push every worker over it), not sustained outages. A recycle takes ~4s,
 *  so a single 2s retry landed inside it and failed two deploys on
 *  2026-09-30. */
const RETRY_PAUSES_MS = [2000, 5000];

export async function fetchWithRetry(
  url: string,
  init: RequestInit & { next?: { revalidate?: number } },
): Promise<Response | null> {
  for (let attempt = 0; attempt <= RETRY_PAUSES_MS.length; attempt++) {
    try {
      const res = await fetch(url, init);
      if (res.ok || res.status === 404) return res;
    } catch {
      // fall through to the retry
    }
    if (attempt < RETRY_PAUSES_MS.length)
      await new Promise((r) => setTimeout(r, RETRY_PAUSES_MS[attempt]));
  }
  return null;
}

export async function fetchReleaseFeed(
  days: number,
): Promise<ReleaseFeed | null> {
  try {
    const res = await fetchWithRetry(
      `${API_BASE_URL}/news/releases/?days=${days}`,
      {
        next: { revalidate: 1800 },
      },
    );
    if (!res || !res.ok) return null;
    const data = await res.json();
    return {
      days: Number(data.days) || days,
      since: data.since || "",
      until: data.until || "",
      count: Number(data.count) || 0,
      company_count: Number(data.company_count) || 0,
      releases: Array.isArray(data.releases) ? data.releases : [],
    };
  } catch {
    return null;
  }
}

/**
 * Releases from companies with a project in the facet's commodities.
 * Stored values are lowercase; facet queries are compared the same way.
 * "rare_earths" and "rare earths" are both seen in the wild, so underscores
 * are read as spaces on both sides.
 */
export function filterByFacet(
  releases: FeedRelease[],
  facet: FacetConfig,
): FeedRelease[] {
  const wanted = new Set(facet.query.map(norm));
  return releases.filter((r) =>
    (r.commodities || []).some((c) => wanted.has(norm(c))),
  );
}

function norm(value: string): string {
  return value.trim().toLowerCase().replace(/_/g, " ");
}

export function commodityPageIndexable(count: number): boolean {
  return count >= MIN_INDEXABLE_COMMODITY_NEWS;
}

export function distinctCompanies(releases: FeedRelease[]): number {
  return new Set(releases.map((r) => r.company?.id)).size;
}
