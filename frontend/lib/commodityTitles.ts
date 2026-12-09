/**
 * Titles of the commodity pages (/companies/commodity/<slug>).
 *
 * Six pages take the words of the search with the volume (SEO plan,
 * 2026-12-09; Keyword Planner, Nov 2025 - Oct 2026, Canada / US / Australia
 * a month): "canadian gold stocks" 5,580, "copper mining stocks" 2,880,
 * "critical minerals stocks" 1,120, "uranium mining stocks" 610, and since
 * the plan's leftovers "rare earth stocks" 7,580 (the largest single search
 * in the plan, mostly US) and "junior silver mining stocks" 190. Each title
 * is "{lead}: {N} {tail}", its h1 (the facet's, lib/commodityFacets.ts)
 * "{lead}: {tail}", and the facet's opening sentence uses the same words. The other facets
 * keep "{Label} Mining Companies — {N} Junior {Label} Stocks".
 *
 * "Canadian" counts only the listings on the TSX, TSX-V and CSE: the gold
 * list also holds a few ASX, NYSE American and unlisted companies (5 of 270
 * on 2026-12-09), so its title gives the Canadian count and the page states
 * both. No imports: tests/unit/commodityTitles.test.mjs loads it as is.
 */

export type SearchTitle = {
  lead: string;
  tail: string;
  /** The count in the title is of TSX, TSX-V and CSE listings only. */
  canadianOnly?: boolean;
};

export const SEARCH_TITLES: Record<string, SearchTitle> = {
  gold: {
    lead: "Canadian Gold Stocks",
    tail: "Junior Gold Mining Companies",
    canadianOnly: true,
  },
  copper: { lead: "Copper Mining Stocks", tail: "Junior Copper Companies" },
  uranium: { lead: "Uranium Mining Stocks", tail: "Junior Uranium Companies" },
  silver: { lead: "Silver Mining Stocks", tail: "Junior Silver Companies" },
  "rare-earths": {
    lead: "Rare Earth Stocks",
    tail: "Junior Rare Earth Companies",
  },
  "critical-minerals": {
    lead: "Critical Minerals Stocks",
    tail: "Junior Critical Minerals Companies",
  },
};

export const CANADIAN_EXCHANGES = ["tsx", "tsxv", "cse"];

/** The page's own title is kept within this (the root layout adds the
 *  site's name after it). */
export const FACET_TITLE_MAX = 70;

type Listed = { exchange?: string | null };

export function canadianCount(companies: Listed[]): number {
  return companies.filter((c) =>
    CANADIAN_EXCHANGES.includes((c.exchange || "").toLowerCase()),
  ).length;
}

/** The number the title gives: the Canadian listings for a
 *  `canadianOnly` page, every company otherwise. */
export function titleCount(slug: string, companies: Listed[]): number {
  return SEARCH_TITLES[slug]?.canadianOnly
    ? canadianCount(companies)
    : companies.length;
}

export function facetTitle(
  slug: string,
  label: string,
  companies: Listed[],
): string {
  const search = SEARCH_TITLES[slug];
  const count = titleCount(slug, companies);
  if (search) {
    return count > 0
      ? `${search.lead}: ${count} ${search.tail}`
      : `${search.lead}: ${search.tail}`;
  }
  // The metal's name once when the title would pass 70 characters
  // ("Critical Minerals" ran to 72, 2026-12-08).
  const full = `${label} Mining Companies — ${count > 0 ? `${count} Junior ` : "Junior "}${label} Stocks`;
  return full.length <= FACET_TITLE_MAX
    ? full
    : `${label} Mining Companies — ${count > 0 ? `${count} ` : ""}Junior Stocks`;
}

/** The meta description's first sentence. */
export function descriptionLead(
  slug: string,
  label: string,
  companies: Listed[],
): string {
  const search = SEARCH_TITLES[slug];
  const count = titleCount(slug, companies);
  const n = count > 0 ? `${count} ` : "";
  if (search?.canadianOnly) {
    return `Browse ${n}${search.lead.toLowerCase().replace(/^canadian/, "Canadian")}: ${search.tail.toLowerCase()} on the TSX-V, TSX and CSE.`;
  }
  if (search) {
    return `Browse ${n}${search.lead.toLowerCase()}: the ${search.tail.toLowerCase()} on file.`;
  }
  return `Browse ${count > 0 ? count : "junior"} ${label.toLowerCase()} mining companies and exploration stocks.`;
}

/** The line under the intro: every company on the page, and for a
 *  `canadianOnly` page the Canadian listings among them when they differ. */
export function countLine(
  slug: string,
  label: string,
  companies: Listed[],
): string {
  const total = companies.length;
  const base = `${total} ${label.toLowerCase()} ${total === 1 ? "company" : "companies"} in our database`;
  if (!SEARCH_TITLES[slug]?.canadianOnly) return `${base}.`;
  const canadian = canadianCount(companies);
  return canadian === total || total === 0
    ? `${base}.`
    : `${base}, ${canadian} of them listed on the TSX, TSX-V or CSE.`;
}
