/**
 * Commodity x exchange pages, /companies/commodity/{metal}/{exchange}
 * (SEO plan of 2026-12-09, a test of three pages).
 *
 * WHY THREE. Search Console's 90 days to 2026-12-06 held 247 impressions and
 * no click on searches that name an exchange and a metal, the site showing
 * its commodity page or the homepage at positions 20 to 48: "junior gold
 * stocks tsx" (58), "tsxv gold juniors" (44), "tsx copper stocks" (25),
 * "best tsxv gold junior stocks" (20), "top tsxv gold stocks" (18). Keyword
 * Planner reports no volume for them, so this is a small test, not a new
 * page type: the three combinations with the most of those impressions that
 * also hold ten companies. On 2026-12-09: gold on the TSX Venture 191
 * companies, gold on the TSX 33, copper on the TSX Venture 82 (copper on
 * the TSX has 8, and no metal has ten ASX companies on file).
 *
 * THE RULES (the plan's, for any combination page). A page exists only for
 * a pair in EXCHANGE_PAGES, and only while it lists MIN_EXCHANGE_COMPANIES
 * or more: under that it is a 404 and out of the sitemap, never a thin page
 * with a noindex tag that a cache could keep. Its figures are its own
 * (market value, US symbols, the group's rounds, releases and resources),
 * not the parent page's again. Judge at 28 days on those searches; a pair
 * that earns nothing comes out of the list.
 *
 * No imports: tests/unit/commodityExchange.test.mjs loads it from a data URL.
 */

export const MIN_EXCHANGE_COMPANIES = 10;
export const EXCHANGE_TITLE_MAX = 70;

export type ExchangePage = { commodity: string; exchange: string };

export const EXCHANGE_PAGES: ExchangePage[] = [
  { commodity: "gold", exchange: "tsxv" },
  { commodity: "gold", exchange: "tsx" },
  { commodity: "copper", exchange: "tsxv" },
];

export type ExchangeInfo = {
  /** As a title and a table print it: "TSXV". */
  short: string;
  /** In a sentence: "the TSX Venture Exchange". */
  name: string;
  /** The title's tail after the count, with {Metal} for the label. */
  tail: string;
  /** What a listing there means, for the page's own paragraph. */
  about: string;
};

export const EXCHANGE_INFO: Record<string, ExchangeInfo> = {
  tsxv: {
    short: "TSXV",
    name: "TSX Venture Exchange",
    tail: "Junior {Metal} Companies on the TSX Venture",
    about:
      "The TSX Venture Exchange is the junior board of TMX Group and the home listing of most exploration-stage miners. Its issuers file the same disclosure as any Canadian public company, NI 43-101 technical reports included, and are held to lower size tests than the senior exchange: a Venture listing describes a company's stage, not its quality.",
  },
  tsx: {
    short: "TSX",
    name: "Toronto Stock Exchange",
    tail: "{Metal} Mining Companies Listed in Toronto",
    about:
      "The Toronto Stock Exchange is Canada's senior market. A miner listed there has usually graduated from the TSX Venture Exchange: it meets higher listing standards, and index funds and institutions that cannot hold Venture stocks can own it. The companies here are the larger explorers, developers and producers on file.",
  },
  cse: {
    short: "CSE",
    name: "Canadian Securities Exchange",
    tail: "Junior {Metal} Companies on the CSE",
    about:
      "The Canadian Securities Exchange is an independent exchange with no link to TMX Group, home to many early-stage explorers. Its issuers file the same disclosure as any Canadian public company, NI 43-101 technical reports included.",
  },
};

export function isExchangePage(commodity: string, exchange: string): boolean {
  return EXCHANGE_PAGES.some(
    (p) => p.commodity === commodity && p.exchange === exchange,
  );
}

/** The pairs of the test for one commodity page, in the list's order. */
export function exchangePagesFor(commodity: string): ExchangePage[] {
  return EXCHANGE_PAGES.filter((p) => p.commodity === commodity);
}

type Listed = { exchange?: string | null };

export function onExchange<T extends Listed>(
  companies: T[],
  exchange: string,
): T[] {
  return companies.filter(
    (c) => (c.exchange || "").trim().toLowerCase() === exchange,
  );
}

/** "TSXV Gold Stocks: 191 Junior Gold Companies on the TSX Venture"; the
 *  place is given up when the whole would pass 70 characters. */
export function exchangeTitle(
  label: string,
  exchange: string,
  count: number,
): string {
  const info = EXCHANGE_INFO[exchange];
  if (!info) return `${label} Mining Companies`;
  const lead = `${info.short} ${label} Stocks`;
  const n = count > 0 ? `${count} ` : "";
  const full = `${lead}: ${n}${info.tail.replace("{Metal}", label)}`;
  return full.length <= EXCHANGE_TITLE_MAX
    ? full
    : `${lead}: ${n}${label} Companies`;
}

/** The h1: the title without its count. */
export function exchangeH1(label: string, exchange: string): string {
  return exchangeTitle(label, exchange, 0);
}

/** One sentence within 160 characters, the count first. */
export function exchangeDescription(
  label: string,
  exchange: string,
  count: number,
): string {
  const info = EXCHANGE_INFO[exchange];
  const metal = label.toLowerCase();
  const where = info ? `the ${info.name}` : "this exchange";
  const full = `${count} ${metal} companies listed on ${where}: market value in Canadian and US dollars, US trading symbols, resource estimates, financings and news.`;
  return full.length <= 160
    ? full
    : `${count} ${metal} companies listed on ${where}: market value, US trading symbols, resource estimates, financings and news.`;
}

function num(x: string | number | null | undefined): number | null {
  if (x === null || x === undefined || x === "") return null;
  const n = typeof x === "number" ? x : Number(x);
  return Number.isFinite(n) ? n : null;
}

type Valued = {
  current_price?: string | number | null;
  shares_outstanding?: string | number | null;
  market_cap_usd?: string | number | null;
};

/** The stored close times the share count, or null without both. */
export function capOf(c: Valued): number | null {
  const price = num(c.current_price);
  const shares = num(c.shares_outstanding);
  return price && shares && price > 0 && shares > 0 ? price * shares : null;
}

export type CapFigures = {
  /** Companies with a close and a share count on file. */
  valued: number;
  /** Their market values added, in the listing's currency. */
  total: number;
  /** The same in US dollars, from the stored figure, where each has one. */
  totalUsd: number;
  median: number | null;
};

export function capFigures(companies: Valued[]): CapFigures {
  const caps: number[] = [];
  let totalUsd = 0;
  for (const c of companies) {
    const cap = capOf(c);
    if (cap === null) continue;
    caps.push(cap);
    const usd = num(c.market_cap_usd);
    if (usd && usd > 0) totalUsd += usd;
  }
  caps.sort((a, b) => a - b);
  const mid = Math.floor(caps.length / 2);
  const median = !caps.length
    ? null
    : caps.length % 2
      ? caps[mid]
      : (caps[mid - 1] + caps[mid]) / 2;
  return {
    valued: caps.length,
    total: caps.reduce((sum, x) => sum + x, 0),
    totalUsd,
    median,
  };
}

/** The `n` largest by market value, largest first; companies without a
 *  value are left out. */
export function largestByCap<T extends Valued>(companies: T[], n: number): T[] {
  return companies
    .filter((c) => capOf(c) !== null)
    .sort((a, b) => (capOf(b) as number) - (capOf(a) as number))
    .slice(0, n);
}
