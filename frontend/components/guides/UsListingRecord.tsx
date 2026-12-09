import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import {
  RECORD_API_BASE,
  RECORD_REVALIDATE,
  listingNote,
  wholePct,
  type RecordCompany,
} from "./recordFormat";

type MarketCount = { market: string; label: string; companies: number };

type UsCompany = RecordCompany & {
  us_symbol: string;
  us_market: string;
  us_market_label: string;
};

export type UsListingSummary = {
  listed: number;
  with_us_symbol: number;
  by_market: MarketCount[];
  largest: UsCompany[];
};

async function fetchSummary(): Promise<UsListingSummary | null> {
  try {
    const r = await fetch(`${RECORD_API_BASE}/listing-stats/us/`, {
      next: { revalidate: RECORD_REVALIDATE },
    });
    if (!r.ok) return null;
    return (await r.json()) as UsListingSummary;
  } catch {
    return null;
  }
}

/**
 * The US-reader guide's "in the record" section: how many of the
 * Canadian-listed companies on file name a US trading symbol in their own
 * releases, by the market they name, from `listing-stats/us/` (backend
 * core/listing_stats.py). Rendered on the server; nothing at all when the
 * API does not answer.
 */
export default async function UsListingRecord() {
  const s = await fetchSummary();
  if (!s || s.with_us_symbol === 0 || s.listed === 0) return null;
  return (
    <section id="in-the-record" className="mb-16">
      <h2 className="text-3xl font-bold text-gold-400 mb-4">
        US symbols in the record
      </h2>
      <p className="text-slate-300 mb-4 leading-relaxed">
        Of the {s.listed.toLocaleString("en-US")} companies on file here with a
        TSX, TSX Venture or CSE listing,{" "}
        <strong className="text-gold-400">
          {s.with_us_symbol.toLocaleString("en-US")} (
          {wholePct((s.with_us_symbol * 100) / s.listed)})
        </strong>{" "}
        name a US trading symbol beside their home ticker in their own news
        releases. The market is the one each company names:
      </p>
      <div className="overflow-x-auto mb-6">
        <table className="w-full border border-slate-700 text-slate-300 text-sm">
          <thead className="bg-slate-800">
            <tr>
              <th className="border border-slate-700 px-3 py-2 text-left text-gold-400">
                US market named
              </th>
              <th className="border border-slate-700 px-3 py-2 text-right text-gold-400">
                Companies
              </th>
            </tr>
          </thead>
          <tbody>
            {s.by_market.map((m) => (
              <tr key={m.market}>
                <td className="border border-slate-700 px-3 py-2">{m.label}</td>
                <td className="border border-slate-700 px-3 py-2 text-right tabular-nums">
                  {m.companies.toLocaleString("en-US")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {s.largest.length > 0 && (
        <>
          <h3 className="text-xl font-bold text-slate-200 mb-2">
            The largest of them by market value
          </h3>
          <ul className="space-y-2 text-slate-300 mb-4 list-none pl-0">
            {s.largest.map((c) => (
              <li key={c.id}>
                <Link
                  href={companyHref(c)}
                  className="font-semibold text-gold-400 hover:underline"
                >
                  {c.name}
                </Link>
                {listingNote(c)}: {c.us_market_label}: {c.us_symbol}
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="text-sm text-slate-400 mb-0 leading-relaxed">
        A symbol is taken from a company&apos;s own listing line, in two of its
        releases, and read again each week; a company that names none in its
        releases is not counted even if a quote exists. Each profile in the{" "}
        <Link href="/companies" className="text-gold-400 hover:underline">
          company database
        </Link>{" "}
        shows the home ticker and the US symbol side by side, with the market
        value in both currencies.
      </p>
    </section>
  );
}
