import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { tickerLine } from "@/lib/companySeo";
import { titleCase } from "@/lib/companyFormat";
import type { SimilarCompany } from "@/lib/companyExtrasApi";

/**
 * Companies whose profile vector (description, tagline, projects) sits
 * nearest to this one's (GET /api/companies/<id>/similar/).
 *
 * Next to the related-companies ring, never instead of it: the ring is
 * alphabetical on purpose so every profile gets inbound links from its
 * peers (lib/relatedCompanies.ts), while nearest-neighbour lists hand them
 * to whoever is most typical. This block is for the reader; the ring is for
 * the crawl.
 */
export default function SimilarCompanies({
  companies,
}: {
  companies: SimilarCompany[];
}) {
  if (!companies.length) return null;
  return (
    <div className="mt-8">
      <h3 className="text-lg font-semibold text-slate-200 mb-1">
        Similar companies
      </h3>
      <p className="text-slate-500 text-sm mb-3">
        Closest by what they describe and the projects they hold.
      </p>
      <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-6 gap-y-2 text-sm">
        {companies.map((c) => {
          const line = tickerLine({
            name: c.name,
            ticker_symbol: c.ticker,
            exchange: c.exchange,
          });
          const meta = [line, titleCase(c.commodity)].filter(Boolean);
          return (
            <li key={c.id}>
              <Link
                href={companyHref(c)}
                className="text-gold-300 hover:underline"
              >
                {c.name}
              </Link>
              {meta.length > 0 && (
                <span className="text-slate-500"> · {meta.join(" · ")}</span>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
