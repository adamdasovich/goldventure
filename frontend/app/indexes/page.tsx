import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import IndexesClient from "./IndexesClient";
import type { IndexHistory, IndexSummary } from "@/lib/indexes";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 600;

// null only on an API 404; anything else throws (lib/apiFetch.ts), so ISR
// keeps the last good render instead of caching an empty page.
async function getJson<T>(path: string): Promise<T | null> {
  return fetchJsonOr404<T>(`${API_BASE_URL}${path}`, {
    next: { revalidate: 600 },
  });
}

/**
 * /indexes: the five tiles, one chart with an index selector and the metal
 * overlay, and the methodology in plain words. The levels are computed
 * after the 4:30 PM ET price fetch (core/index_calc.py).
 */
export default async function IndexesPage() {
  const [list, master] = await Promise.all([
    getJson<{
      indexes: IndexSummary[];
      year_reviews?: { year: number; through: string }[];
    }>("/indexes/"),
    getJson<IndexHistory>("/indexes/jmi/history/?days=365&overlay=1"),
  ]);
  return (
    <div className="min-h-screen">
      <SiteHeader active="/indexes" />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <header className="mb-6">
          <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
            Benchmarks · calculated every trading day
          </p>
          <h1 className="mt-1 font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
            JMI Junior Mining Indexes
          </h1>
          <p className="mt-3 max-w-2xl text-slate-300">
            How the Canadian-listed juniors on this platform are doing as a
            group, and by metal. Market-cap weighted, 1,000 on March 2, 2026,
            from the same closes that price every company page here.
          </p>
          {/* A year in review is listed once published (the command's
              --publish, core/index_year_review.py). */}
          {(list?.year_reviews ?? []).map((r) => (
            <p key={r.year} className="mt-3 text-sm">
              <Link
                href={`/indexes/${r.year}`}
                className="text-gold-400 hover:underline"
              >
                The JMI in {r.year}: the year in review
              </Link>
            </p>
          ))}
        </header>
        <IndexesClient
          initialList={list?.indexes ?? []}
          initialHistory={master}
        />
      </main>
    </div>
  );
}
