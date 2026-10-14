/**
 * Display helpers shared by a company profile's interactive header and its
 * server-rendered summary, so both agree on the same page. (They diverged
 * once: each file carried its own copy of the C$ rule and the snake_case
 * de-snaker.)
 */

/**
 * Currency prefix for figures quoted in the listing currency: price, market
 * cap and financing amounts. The Canadian exchanges report in C$, the ASX
 * in A$; anything else is shown as a plain $. Metal prices are USD and
 * never pass through here.
 */
export function listingPrefix(exchange?: string | null): string {
  const ex = (exchange || "").toLowerCase();
  if (["tsx", "tsxv", "cse"].includes(ex)) return "C$";
  if (ex === "asx") return "A$";
  return "$";
}

/** "multi_metal" → "Multi metal". Commodity, stage and category keys are snake_case. */
export function titleCase(s?: string | null): string {
  if (!s) return "";
  const t = s.replace(/_/g, " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
}
