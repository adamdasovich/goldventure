/**
 * Real last-modified dates for static routes, used by the sitemap.
 *
 * WHY THIS FILE EXISTS
 *
 * Every static route previously emitted `lastModified: new Date()`. Because
 * the sitemap regenerates hourly, that meant all 53 static URLs claimed to
 * have changed at the exact moment the sitemap was built — a fresh timestamp
 * every hour, forever.
 *
 * Google only honours `lastmod` when it is "consistently and verifiably
 * accurate". A sitemap where everything was modified seconds ago fails that
 * test, and the documented consequence is that lastmod is ignored for the
 * whole site. On 2026-08-18 Search Console had not re-read this sitemap since
 * 2026-02-10, and this was the most likely contributing signal.
 *
 * The dates below were seeded from git history — the last commit that touched
 * each route's page file — so they started truthful.
 *
 * MAINTENANCE: when you make a *content* change to one of these pages, update
 * its date here. A styling tweak is not a content change and should not be
 * recorded as one; claiming freshness that does not exist is the exact problem
 * this file was created to fix. Routes absent from this map emit no lastmod at
 * all, which is the correct behaviour when the date is unknown — Google falls
 * back to its own heuristics rather than being told something false.
 */
export const ROUTE_LAST_MODIFIED: Record<string, string> = {
  // The link block of companies by metal, news and guides (2026-12-09).
  "/": "2026-12-09",
  "/companies": "2026-08-09",
  "/glossary": "2026-08-04",
  "/metals": "2026-11-03",
  "/indexes": "2026-10-12",
  "/indexes/methodology": "2026-10-12",
  "/insiders": "2026-09-24",
  "/investor-tools/insider-placements": "2026-09-24",
  "/insiders/people": "2026-09-24",
  "/financial-hub": "2026-11-03",
  "/financial-hub/subscription-agreements-guide": "2025-12-15",
  "/pricing": "2026-08-18",
  "/properties": "2026-09-14",
  "/store": "2025-12-17",
  "/store/vault": "2025-12-17",
  "/store/field-gear": "2025-12-17",
  "/store/resource-library": "2025-12-17",
  "/closed-financings": "2026-11-03",
  "/open-financings": "2026-11-03",
  // Rewritten: publisher, funding, independence, sources (2026-12-09).
  "/about": "2026-12-09",
  "/privacy": "2026-12-11",
  // In force since 2026-12-09 (lib/terms.ts); move with TERMS_UPDATED.
  "/terms": "2026-12-09",
  // Data sources and methods, one block per dataset (2026-12-09). Move it
  // when a pipeline's description on the page changes.
  "/methods": "2026-12-09",
  "/platform": "2026-11-03",
  "/daily-briefing": "2026-11-03",
  "/advertise": "2026-11-10",
  // Its server HTML lists what Socrates can do since 2026-12-08.
  "/ask-socrates": "2026-12-08",

  // Guides
  // Retitled for what the guides explain (2026-12-09).
  "/guides": "2026-12-09",
  "/guides/junior-gold-mining-companies-guide": "2026-11-03",
  "/guides/critical-minerals-guide": "2026-01-24",
  // Read against each guide's prose on 2026-12-09: the drill guide's worked
  // examples were corrected on 2026-09-06 (54ba6860: the grade bands and the
  // true-width sum), as were the NI 43-101 guide's (the AuEq example); the
  // other guides' edits since their dates were links, Socrates blocks,
  // count floors and metadata, which this file's rule does not count.
  // The NI 43-101 guide gained its "reports in the record" section on
  // 2026-12-09 (its reviewed technical text unchanged).
  "/guides/how-to-read-ni-43-101-report": "2026-12-09",
  "/guides/inferred-vs-indicated-vs-measured-resources": "2026-05-28",
  "/guides/how-to-interpret-mining-drill-results": "2026-09-06",
  "/guides/gold-grade-explained": "2026-12-08",
  "/guides/how-junior-mining-companies-raise-money": "2026-09-10",
  "/guides/private-placements-and-warrants": "2026-09-10",
  "/guides/data-exports": "2026-11-04",
  "/guides/how-to-invest-in-junior-mining-stocks": "2026-11-17",
  "/guides/how-to-evaluate-junior-mining-stocks": "2026-09-10",
  "/guides/tsxv-mining-stocks": "2026-09-10",
  // Reworked for "flow through shares" + "canada" (SEO plan, 2026-12-09):
  // dated federal credits, the provinces, the rounds on file.
  "/guides/flow-through-shares-explained": "2026-12-09",
  "/guides/junior-uranium-stocks": "2026-09-10",
  "/guides/junior-mining-newsletters": "2026-09-10",
  "/guides/junior-mining-index": "2026-10-17",
  // Three new guides (SEO plan, 2026-12-09): the LIFE exemption, JORC
  // beside NI 43-101 (the Australian entry), and how TSX-V and CSE shares
  // trade in the United States.
  "/guides/life-offerings-explained": "2026-12-09",
  "/guides/jorc-vs-ni-43-101": "2026-12-09",
  "/guides/how-canadian-mining-stocks-trade-in-the-us": "2026-12-09",

  // Reports
  "/reports/weekly": "2026-11-03",
  "/reports/financings": "2026-11-03",

  // Investor tools — the index and all 19 tool pages were rewritten from
  // stub pages into full content on 2026-08-18/19.
  "/investor-tools": "2026-11-03",
  "/investor-tools/drill-scanner": "2026-08-18",
  "/investor-tools/liquidity-screener": "2026-08-18",
  "/investor-tools/signal-to-noise": "2026-08-18",
  "/investor-tools/warrant-radar": "2026-08-18",
  "/investor-tools/peer-comparison": "2026-08-18",
  "/investor-tools/metal-correlation": "2026-08-18",
  "/investor-tools/dilution-tracker": "2026-08-18",
  "/investor-tools/resource-growth": "2026-08-18",
  "/investor-tools/ni43-101-analyzer": "2026-08-18",
  "/investor-tools/grade-ranker": "2026-08-19",
  "/investor-tools/catalyst-impact": "2026-08-19",
  "/investor-tools/unusual-activity": "2026-08-19",
  "/investor-tools/due-diligence": "2026-08-19",
  "/investor-tools/portfolio-xray": "2026-08-19",
  "/investor-tools/financing-flow": "2026-08-19",
  "/investor-tools/stock-comparator": "2026-08-19",
  "/investor-tools/sector-pulse": "2026-08-19",
  "/investor-tools/catalyst-calendar": "2026-08-19",
  "/investor-tools/property-valuation": "2026-08-19",
};

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

/**
 * The ISO date of a route in the map, for a page that prints its own date
 * (a guide's Article dateModified and its "Updated" line). Throws for a
 * route not in the map, so such a page cannot build without one. Until
 * 2026-12-09 the guides typed their dates by hand and 4 of 16 disagreed
 * with this map (SEO plan): the critical-minerals guide said 2026-01-16 in
 * its markup and 2026-01-24 in the sitemap.
 */
export function routeModifiedIso(path: string): string {
  const iso = ROUTE_LAST_MODIFIED[path];
  if (!iso) throw new Error(`${path} has no date in ROUTE_LAST_MODIFIED`);
  return iso;
}

/** The same date as "May 28, 2026", the guides' own style. */
export function routeModifiedLong(path: string): string {
  const [y, m, d] = routeModifiedIso(path).split("-").map(Number);
  return `${MONTHS[m - 1]} ${d}, ${y}`;
}

/**
 * lastModified for a static route, or undefined when we do not know.
 *
 * Returning undefined omits the tag. That is deliberate: an absent lastmod is
 * honest, whereas a fabricated one degrades every other lastmod on the site.
 */
export function lastModifiedFor(path: string): Date | undefined {
  const iso = ROUTE_LAST_MODIFIED[path];
  return iso ? new Date(`${iso}T00:00:00Z`) : undefined;
}

/**
 * Turn a date coming from the API into a lastmod we are willing to publish.
 *
 * Returns undefined for anything missing or unparseable, and clamps future
 * dates to now. Four companies were emitting a lastmod ahead of today —
 * 2026-11-02 in the worst case — because a mis-parsed release_date had put a
 * press release in the future. A lastmod that has not happened yet is invalid
 * and undermines the credibility of every other date in the file, so the
 * sitemap defends against bad upstream data rather than trusting it.
 *
 * The underlying date-parsing bug is a separate matter; this stops it reaching
 * Google either way.
 */
export function safeLastModified(value?: string | null): Date | undefined {
  if (!value) return undefined;
  const d = new Date(value.length === 10 ? `${value}T00:00:00Z` : value);
  if (Number.isNaN(d.getTime())) return undefined;
  const now = new Date();
  return d > now ? now : d;
}
