/**
 * Commodity landing-page facets.
 *
 * Shared by `app/companies/commodity/[commodity]/page.tsx` (which renders them)
 * and `app/sitemap.ts` (which decides whether to submit them). Keeping one
 * source of truth is the point: the two lists previously drifted, and the
 * sitemap ended up submitting URLs that self-applied `noindex` — a page that is
 * both submitted and noindexed is a direct quality signal against the domain.
 */

import { fetchOr404 } from "@/lib/apiFetch";
import {
  EXCHANGE_PAGES,
  MIN_EXCHANGE_COMPANIES,
  onExchange,
  type ExchangePage,
} from "@/lib/commodityExchange";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/** Below this many companies a facet is too thin to index or submit. */
export const MIN_INDEXABLE = 3;

export type FacetConfig = {
  /** URL slug */
  slug: string;
  /** Human label, e.g. "Gold" */
  label: string;
  /**
   * `primary_commodity` values to match. The API compares case-insensitively
   * (`__iexact`), so casing here is cosmetic — but genuine synonyms
   * ("REE" vs "Rare Earths") still have to be listed explicitly.
   */
  query: string[];
  /** H1. A facet in SEARCH_TITLES (lib/commodityTitles.ts) has
   *  "{lead}: {tail}", and its intro opens with the same words. */
  h1: string;
  /** Unique intro prose — the SEO payload. Two short paragraphs. */
  intro: string[];
};

// Keep this list tight and high-intent. Each entry is a real search target.
export const FACETS: Record<string, FacetConfig> = {
  gold: {
    slug: "gold",
    label: "Gold",
    query: ["gold", "au"],
    h1: "Canadian Gold Stocks: Junior Gold Mining Companies",
    intro: [
      "Canadian gold stocks at the junior end are the exploration and development-stage gold mining companies searching for the next economic gold deposit — listed on the TSX Venture Exchange (TSXV), the TSX or the CSE, with market caps well under C$500M. They carry more risk than producers but offer the leverage that draws investors to the sector.",
      "The companies below all have at least one gold-focused project in our database. Each profile tracks projects, resource estimates, drill results, financings, and press releases. Use it to compare grade, jurisdiction, and stage across the junior gold space.",
    ],
  },
  silver: {
    slug: "silver",
    label: "Silver",
    query: ["silver", "ag"],
    h1: "Silver Mining Stocks: Junior Silver Companies",
    intro: [
      "Silver mining stocks at the junior end, the junior silver companies, explore for and develop primary silver deposits, as well as silver-rich polymetallic systems where silver is credited alongside lead, zinc, or gold. Silver's dual role as a monetary and industrial metal makes the juniors especially sensitive to both precious-metals sentiment and solar/electronics demand.",
      "Every company below has a silver-focused project on file. Compare grades (usually reported in g/t Ag), resource categories, and jurisdictions across the group, and drill into each profile for financings and the latest exploration news.",
    ],
  },
  copper: {
    slug: "copper",
    label: "Copper",
    query: ["copper", "cu"],
    h1: "Copper Mining Stocks: Junior Copper Companies",
    intro: [
      "Copper mining stocks at the junior end, the junior copper companies, sit at the center of the electrification thesis — every EV, grid upgrade, and data center needs it, and the discovery pipeline for large new deposits is thin. These companies range from grassroots porphyry explorers to advanced developers advancing feasibility-stage projects.",
      "The companies listed here each hold a copper-focused project. Copper grades are quoted as a percentage (e.g. 0.5% Cu) rather than g/t; compare grade, tonnage, and jurisdiction below, then open a profile for resource estimates, financings, and news.",
    ],
  },
  lithium: {
    slug: "lithium",
    label: "Lithium",
    query: ["lithium", "li"],
    h1: "Lithium Mining Companies & Junior Lithium Stocks",
    intro: [
      "Lithium juniors explore two main deposit types: hard-rock spodumene (pegmatites) and lithium brines. As the anode-to-cathode battery supply chain localizes in North America and Europe, junior lithium explorers have become a proxy for EV and grid-storage demand growth.",
      "Each company below has a lithium-focused project. Hard-rock grades are reported as % Li₂O and brines as ppm/mg-L lithium — different units for different deposit styles. Compare stage and jurisdiction here, then open a profile for the full picture.",
    ],
  },
  nickel: {
    slug: "nickel",
    label: "Nickel",
    query: ["nickel", "ni"],
    h1: "Nickel Mining Companies & Junior Nickel Stocks",
    intro: [
      "Nickel juniors target sulphide and laterite deposits that feed both stainless steel and the battery supply chain. Class-1 battery-grade nickel is the prize for EV-focused investors, and sulphide discoveries in stable jurisdictions command a premium.",
      "The companies below each hold a nickel-focused project. Compare grade (% Ni), deposit type, and jurisdiction across the group, and open any profile for resource estimates, financings, and exploration updates.",
    ],
  },
  cobalt: {
    slug: "cobalt",
    label: "Cobalt",
    query: ["cobalt", "co"],
    h1: "Cobalt Mining Companies & Junior Cobalt Stocks",
    intro: [
      "Cobalt juniors offer exposure to a critical battery metal whose supply is concentrated in the DRC — driving Western investors and automakers toward alternative, ethically sourced deposits. Cobalt is usually a by-product credit in nickel-copper systems rather than a primary target.",
      "Each company here has a cobalt-focused project on file. Review grades, deposit context, and jurisdiction below, then open a profile for the detailed project, financing, and news history.",
    ],
  },
  uranium: {
    slug: "uranium",
    label: "Uranium",
    query: ["uranium", "u3o8"],
    h1: "Uranium Mining Stocks: Junior Uranium Companies",
    intro: [
      "Uranium mining stocks at the junior end, the junior uranium companies, have re-rated as nuclear power returns to the clean-energy conversation and the spot price recovers from a decade-long bear market. The Athabasca Basin in Canada hosts the world's highest-grade deposits and dominates junior exploration interest.",
      "The companies below each hold a uranium-focused project. Grades are reported as % U₃O₈ and can vary by orders of magnitude between basin styles. Compare grade, stage, and jurisdiction here, then open a profile for resources, financings, and news.",
    ],
  },
  "rare-earths": {
    slug: "rare-earths",
    label: "Rare Earths",
    // "rare_earths" is the Project model's own key — what the editor and the
    // /companies filter write. Without it, normalising the 8 legacy "ree" rows
    // would empty this page.
    query: [
      "rare_earths",
      "rare earths",
      "rare earth",
      "rare earth elements",
      "ree",
      "treo",
    ],
    h1: "Rare Earth Stocks: Junior Rare Earth Companies",
    intro: [
      "Rare earth stocks at the junior end, the junior rare earth companies, explore for rare earth element (REE) deposits, and they are strategically important because a handful of magnet metals — neodymium, praseodymium, dysprosium, terbium — are essential to EV motors, wind turbines, and defense systems, yet processing is heavily concentrated in China. Western supply-chain independence is the core investment thesis.",
      "Each company below holds a rare-earth-focused project. Grades are usually quoted as total rare earth oxide (% TREO), but the value sits in the magnet-metal split — check each profile. Compare deposit type and jurisdiction here, then dive into the details.",
    ],
  },
  graphite: {
    slug: "graphite",
    label: "Graphite",
    query: ["graphite"],
    h1: "Graphite Mining Companies & Junior Graphite Stocks",
    intro: [
      "Graphite juniors supply the largest single component of a lithium-ion battery by weight — the anode. Natural flake graphite and its downstream conversion to coated spherical purified graphite (CSPG) are the focus for battery-supply-chain investors seeking a China alternative.",
      "The companies below each hold a graphite-focused project. Flake size distribution and purity (% Cg) matter as much as tonnage. Compare across the group here, then open a profile for resource, financing, and news detail.",
    ],
  },
};

// Multi-commodity umbrella facet — points at the critical-minerals guide.
export const CRITICAL: FacetConfig = {
  slug: "critical-minerals",
  label: "Critical Minerals",
  query: [
    "lithium",
    "copper",
    "nickel",
    "cobalt",
    "graphite",
    "rare_earths",
    "rare earths",
    "rare earth",
    "rare earth elements",
    "ree",
    "uranium",
    "manganese",
    "vanadium",
    "tin",
  ],
  h1: "Critical Minerals Stocks: Junior Critical Minerals Companies",
  intro: [
    "Critical minerals stocks at the junior end, the junior critical minerals companies, explore for the metals governments have flagged as essential to energy and defense supply chains yet vulnerable to supply disruption — lithium, copper, nickel, cobalt, graphite, rare earths, uranium, and more. Junior explorers are where most new Western supply will have to come from.",
    "The companies below each hold at least one critical-minerals project. For a primer on the sector and its demand drivers, see our critical minerals guide. Compare commodity, stage, and jurisdiction across the group, then open any profile for the full detail.",
  ],
};

/** Every facet, in the order they should appear. */
export const ALL_FACETS: FacetConfig[] = [...Object.values(FACETS), CRITICAL];

export function getFacet(slug: string): FacetConfig | null {
  if (slug === CRITICAL.slug) return CRITICAL;
  return FACETS[slug] ?? null;
}

export type FacetCompany = {
  id: number;
  name: string;
  slug?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
  brief_description?: string | null;
  headquarters_country?: string | null;
  project_count?: number | null;
  // For the table's market cap and US symbol (2026-12-09).
  current_price?: string | number | null;
  shares_outstanding?: number | null;
  market_cap_usd?: string | number | null;
  us_symbol?: string | null;
  us_market?: string | null;
};

/**
 * Fetch every company holding a project in any of `query`, sorted by name.
 *
 * Throws (`ApiUnavailable`, after fetchOr404's retries) when the API does not
 * answer. It used to swallow that and return [], so an outage rendered the
 * commodity pages as "no companies" with a 200 -- and cached that for the
 * ISR window -- and would have had the sitemap drop every facet. An empty
 * list now means the API answered and there are none. The page lets the
 * throw propagate (ISR keeps the last good render; a build fails and
 * deploy.sh keeps the previous one); the sitemap catches it and keeps its
 * last good set.
 *
 * `fresh` bypasses Next's fetch cache. Page rendering leaves it false: those
 * routes carry their own `revalidate`, and a facet listing an hour behind is
 * harmless. The sitemap passes true — see the note on indexableFacets.
 */
export async function fetchFacetCompanies(
  query: string[],
  fresh = false,
): Promise<FacetCompany[]> {
  const commodity = encodeURIComponent(query.join(","));
  let companies: FacetCompany[] = [];
  let page = 1;
  let hasMore = true;
  while (hasMore) {
    const res = await fetchOr404(
      `${API_BASE_URL}/companies/?commodity=${commodity}&page=${page}&page_size=100`,
      fresh ? { next: { revalidate: 60 } } : { next: { revalidate: 3600 } },
    );
    // DRF answers 404 for a page past the last one. The loop follows `next`
    // so it should not get here, but a 404 is "no more", not an outage.
    if (!res) break;
    const data = await res.json();
    const results: FacetCompany[] =
      data.results || (Array.isArray(data) ? data : []);
    companies = [...companies, ...results];
    hasMore = !!data.next;
    page++;
  }
  return companies
    .filter((c) => c.name)
    .sort((a, b) => a.name.localeCompare(b.name));
}

/**
 * Facets with enough companies to be worth submitting. Mirrors the page's own
 * `MIN_INDEXABLE` check, so the sitemap never lists a URL that noindexes itself.
 *
 * Throws when any facet's fetch fails (see fetchFacetCompanies): a set built
 * from a half-answered API is not a smaller truth, and the caller decides
 * whether to keep its last good set or omit the block.
 *
 * Reads live (`fresh`) because this feeds the sitemap. See the note in
 * app/sitemap.ts: Next persists fetch results across builds, so a cached read
 * here would decide facet inclusion from stale counts.
 */
export async function indexableFacets(): Promise<FacetConfig[]> {
  const counted = await Promise.all(
    ALL_FACETS.map(async (facet) => ({
      facet,
      count: (await fetchFacetCompanies(facet.query, true)).length,
    })),
  );
  return counted.filter((c) => c.count >= MIN_INDEXABLE).map((c) => c.facet);
}

/**
 * The commodity x exchange pages that exist today: the pairs of the test
 * (lib/commodityExchange.ts) that list ten companies or more, the bar the
 * page itself applies before it renders. For the sitemap, read live like
 * indexableFacets, and it throws with it when a facet's fetch fails.
 */
export async function indexableExchangePages(): Promise<ExchangePage[]> {
  const counted = await Promise.all(
    EXCHANGE_PAGES.map(async (page) => {
      const facet = getFacet(page.commodity);
      if (!facet) return { page, count: 0 };
      const companies = await fetchFacetCompanies(facet.query, true);
      return { page, count: onExchange(companies, page.exchange).length };
    }),
  );
  return counted
    .filter((c) => c.count >= MIN_EXCHANGE_COMPANIES)
    .map((c) => c.page);
}
