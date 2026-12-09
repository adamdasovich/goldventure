/**
 * A market cap in US dollars beside the listing currency's, for readers in
 * the United States (SEO plan, 2026-12-09). `market_cap_usd` is stamped by
 * the daily price save (shares x close x the day's rate), so a company's own
 * stored figures give the rate it was written at: 0.7015 on every Canadian
 * listing and 0.6581 on the ASX ones that day. No imports: client
 * components read this too.
 */

type Capped = {
  exchange?: string | null;
  market_cap_usd?: string | number | null;
  current_price?: string | number | null;
  shares_outstanding?: string | number | null;
};

function num(v?: string | number | null): number | null {
  const n = typeof v === "string" ? parseFloat(v) : v;
  return n === null || n === undefined || Number.isNaN(n) ? null : n;
}

/** Listings whose figures are not already in US dollars. */
const CONVERTED = new Set(["tsx", "tsxv", "cse", "asx"]);

/**
 * US dollars per unit of the listing currency, from the company's stored
 * figures. Null for a listing already in US dollars, with a figure missing,
 * or outside the band a Canadian or Australian dollar has traded in.
 */
export function usdPerListingUnit(company: Capped): number | null {
  if (!CONVERTED.has((company.exchange || "").trim().toLowerCase()))
    return null;
  const usd = num(company.market_cap_usd);
  const price = num(company.current_price);
  const shares = num(company.shares_outstanding);
  if (!usd || !price || !shares || usd <= 0 || price <= 0 || shares <= 0)
    return null;
  const rate = usd / (price * shares);
  return rate > 0.45 && rate < 1.15 ? rate : null;
}

export function compactMoney(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(0)}K`;
  return Math.round(n).toLocaleString("en-US");
}

/**
 * "US$88.1M" for a market cap of `cap` in the listing currency, at the
 * company's own stored rate; "" when there is no rate. Pass the figure the
 * page prints in C$ or A$, so the two move together.
 */
export function usdCapOf(
  cap: number | null | undefined,
  company: Capped,
): string {
  const rate = usdPerListingUnit(company);
  if (!rate || !cap || cap <= 0) return "";
  return `US$${compactMoney(cap * rate)}`;
}

/** The stored close x shares, or null. */
export function storedCap(company: Capped): number | null {
  const price = num(company.current_price);
  const shares = num(company.shares_outstanding);
  return price && shares && price > 0 && shares > 0 ? price * shares : null;
}
