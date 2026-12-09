import Link from "next/link";
import { exchangeLabel, usListingLine } from "@/lib/companySeo";
import { compactMoney, storedCap, usdCapOf } from "@/lib/usDollars";
import { listingPrefix } from "@/lib/companyFormat";
import { companyHref } from "@/lib/companyUrl";
import type { FacetCompany } from "@/lib/commodityFacets";

/** "C$125.6M": the stored close times the share count, in the listing's
 *  currency; "" without both. */
export function capText(c: {
  exchange?: string | null;
  current_price?: string | number | null;
  shares_outstanding?: string | number | null;
}): string {
  const cap = storedCap(c);
  return cap ? `${listingPrefix(c.exchange)}${compactMoney(cap)}` : "";
}

/**
 * A commodity list's companies as table rows: the company with its one-line
 * description, the home listing with the US symbol under it, the market
 * value in the listing's currency and in US dollars, the headquarters.
 * Rows, not a card and an h2 per company (the copper page had 110 h2
 * headings; SEO plan, 2026-12-09). One component since the commodity x
 * exchange pages of the same day, so the two lists cannot drift apart.
 */
export default function FacetCompanyTable({
  companies,
}: {
  companies: FacetCompany[];
}) {
  return (
    <table className="w-full text-left text-sm">
      <thead className="text-slate-400 border-b border-slate-700">
        <tr>
          <th scope="col" className="py-2 pr-4 font-medium">
            Company
          </th>
          <th scope="col" className="py-2 pr-4 font-medium">
            Listing
          </th>
          <th
            scope="col"
            className="hidden sm:table-cell py-2 pr-4 font-medium"
          >
            Market cap
          </th>
          <th scope="col" className="hidden sm:table-cell py-2 font-medium">
            Headquarters
          </th>
        </tr>
      </thead>
      <tbody>
        {companies.map((c) => (
          <tr key={c.id} className="border-b border-slate-800 align-top">
            <td className="py-3 pr-4">
              <Link
                href={companyHref(c)}
                className="font-semibold text-slate-100 hover:text-gold-300"
              >
                {c.name}
              </Link>
              {c.brief_description && (
                <p className="text-slate-400 mt-1 line-clamp-2">
                  {c.brief_description}
                </p>
              )}
            </td>
            <td className="py-3 pr-4 whitespace-nowrap text-gold-400">
              {c.ticker_symbol
                ? c.exchange
                  ? `${exchangeLabel(c.exchange)}: ${c.ticker_symbol}`
                  : c.ticker_symbol
                : ""}
              {/* The US symbol under the home listing, and on a phone the
                  market cap, whose column is hidden there. */}
              {c.ticker_symbol && usListingLine(c) && (
                <span className="block text-slate-400">{usListingLine(c)}</span>
              )}
              {capText(c) && (
                <span className="block sm:hidden text-slate-400">
                  {capText(c)}
                  {usdCapOf(storedCap(c), c) && (
                    <span className="block">{usdCapOf(storedCap(c), c)}</span>
                  )}
                </span>
              )}
            </td>
            <td className="hidden sm:table-cell py-3 pr-4 whitespace-nowrap text-slate-300">
              {capText(c)}
              {usdCapOf(storedCap(c), c) && (
                <span className="block text-slate-500">
                  {usdCapOf(storedCap(c), c)}
                </span>
              )}
            </td>
            <td className="hidden sm:table-cell py-3 text-slate-500">
              {c.headquarters_country || ""}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
