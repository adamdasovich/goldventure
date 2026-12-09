import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import {
  RECORD_API_BASE,
  RECORD_REVALIDATE,
  type RecordCompany,
} from "./recordFormat";

type AsxCompanies = { count: number; companies: RecordCompany[] };

async function fetchCompanies(): Promise<AsxCompanies | null> {
  try {
    const r = await fetch(`${RECORD_API_BASE}/listing-stats/asx/`, {
      next: { revalidate: RECORD_REVALIDATE },
    });
    if (!r.ok) return null;
    return (await r.json()) as AsxCompanies;
  } catch {
    return null;
  }
}

/**
 * The JORC guide's list of the ASX-listed companies on file, from
 * `listing-stats/asx/` (backend core/listing_stats.py). Rendered on the
 * server; nothing at all when the API does not answer or none is on file.
 */
export default async function AsxCompaniesList() {
  const s = await fetchCompanies();
  if (!s || s.count === 0) return null;
  return (
    <div className="bg-slate-800 border border-slate-700 rounded-lg p-6 my-6">
      <h3 className="text-lg font-bold text-gold-400 mb-2">
        ASX-listed companies on file here
      </h3>
      <p className="text-slate-300 mb-3 text-sm leading-relaxed">
        Most of the companies this site covers are listed in Canada and report
        under NI 43-101. These {s.count === 1 ? "one is" : `${s.count} are`}{" "}
        listed on the ASX and report under the JORC Code; their announcements
        are read from the ASX feed or the company&apos;s own site.
      </p>
      <ul className="flex flex-wrap gap-x-6 gap-y-2 text-slate-300 list-none pl-0 mb-0">
        {s.companies.map((c) => (
          <li key={c.id}>
            <Link
              href={companyHref(c)}
              className="text-gold-400 hover:underline"
            >
              {c.name}
            </Link>
            {c.ticker ? ` (ASX: ${c.ticker})` : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}
