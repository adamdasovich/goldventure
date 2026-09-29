/**
 * Indexing bar and display name for /insiders/people/{number}.
 *
 * Every insider page is the same template: a companies table, three preview
 * filings and a masked remainder. An insider with one or two open-market
 * trades has almost nothing on the page that is theirs, and 536 of the 1,242
 * submitted on 2026-09-29 were that thin -- on a domain with ~950 other pages.
 * Below the bar a page stays reachable from company tabs and the people board
 * but is noindexed and left out of the sitemap. Both places read this one
 * constant (submitted-plus-noindexed is a quality signal against the domain).
 *
 * "Trades" is open-market buys plus sells of equity shares: `buy_count +
 * sell_count` on the person endpoint, `trades` on the sitemap endpoint.
 */
export const MIN_INDEXABLE_INSIDER_TRADES = 3;

export function insiderPageIndexable(
  trades: number | null | undefined,
): boolean {
  return (trades ?? 0) >= MIN_INDEXABLE_INSIDER_TRADES;
}

// A comma in a filer name is SEDI's "Surname, Given" order for a person, but
// entities carry commas too ("Kopernik Global Investors, LLC").
const ENTITY =
  /\b(inc|ltd|llc|llp|lp|l\.p|limited|corp|corporation|company|co|fund|funds|trust|holdings?|capital|partners|partnership|management|investors|investments|group|gmbh|ag|sa|plc|ulc|bank|foundation|estate|resources|mining|metals|energy|ventures|associates|advisors|securities)\b\.?/i;

/**
 * "McLeod, Robert John" -> "Robert John McLeod", the order people search in.
 * Anything that does not look like a person's name is returned unchanged.
 */
export function displayInsiderName(name: string): string {
  const m = /^([^,]+),\s*([^,]+)$/.exec(name.trim());
  if (!m || ENTITY.test(name)) return name.trim();
  return `${m[2].trim()} ${m[1].trim()}`;
}
